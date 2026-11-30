import hmac
import os
from functools import wraps
from urllib.parse import urlencode

from anthropic import Anthropic
from flask import Flask, Response, abort, request
from twilio.request_validator import RequestValidator
from twilio.rest import Client
from twilio.twiml.voice_response import VoiceResponse, Gather


app = Flask(__name__)


def public_url(path):
    """Build a public URL that Twilio can reach."""
    base = os.environ["https://interview-practice-call-coach.onrender.com"].rstrip("/")    # PUBLIC URL CREATED ON RENDER
    return base + path


def twilio_webhook_only(function):
    """Reject webhook requests that did not come from Twilio."""
    @wraps(function)
    def wrapper(*args, **kwargs):
        auth_token = os.environ.get("TWILIO_AUTH_TOKEN")
        if not auth_token:
            abort(500, "TWILIO_AUTH_TOKEN is not configured.")

        base = os.environ["PUBLIC_BASE_URL"].rstrip("/")
        path_and_query = request.full_path
        if path_and_query.endswith("?"):
            path_and_query = path_and_query[:-1]

        validator = RequestValidator(auth_token)
        valid = validator.validate(
            base + path_and_query,
            request.form,
            request.headers.get("X-Twilio-Signature", ""),
        )

        if not valid:
            abort(403)

        return function(*args, **kwargs)

    return wrapper


def ask_claude(system_prompt, user_message, max_tokens=150):
    client = Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    result = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=max_tokens,
        system=system_prompt,
        messages=[{"role": "user", "content": user_message}],
    )
    return result.content[0].text.strip()


@app.get("/")
def home():
    return """
    <h1>Interview Practice Call Coach</h1>
    <p>Enter a job role. The app will call the test phone configured by its owner.</p>
    <form method="post" action="/start">
        <label>App password:
            <input name="password" type="password" required>
        </label>
        <br><br>
        <label>Job role:
            <input name="role" placeholder="Product Manager" maxlength="80" required>
        </label>
        <br><br>
        <button type="submit">Call me</button>
    </form>
    """


@app.post("/start")
def start_call():
    expected_password = os.environ.get("APP_PASSWORD", "")
    entered_password = request.form.get("password", "")

    if not expected_password or not hmac.compare_digest(
        entered_password, expected_password
    ):
        abort(403)

    role = request.form.get("role", "").strip()[:80]
    if not role:
        return "Please enter a job role.", 400

    callback_url = public_url("/voice") + "?" + urlencode({"role": role})

    twilio = Client(
        os.environ["TWILIO_ACCOUNT_SID"],
        os.environ["TWILIO_AUTH_TOKEN"],
    )

    call = twilio.calls.create(
        to=os.environ["TEST_PHONE_NUMBER"],
        from_=os.environ["TWILIO_FROM_NUMBER"],
        url=callback_url,
        method="POST",
    )

    return f"Call started. Call ID: {call.sid}"


@app.post("/voice")
@twilio_webhook_only
def voice():
    role = request.args.get("role", "the job")
    response = VoiceResponse()

    try:
        question = ask_claude(
            "You are a friendly interview coach. Write exactly one short "
            "interview question for the given job role. Return only the question.",
            f"Job role: {role}",
            max_tokens=100,
        )
    except Exception:
        question = f"Tell me why you are interested in working as a {role}."

    response.say(
        "Hello. This is your AI interview practice coach. "
        "This is a practice call you requested."
    )

    answer_url = public_url("/answer") + "?" + urlencode({"role": role})
    gather = response.gather(
        input="speech",
        action=answer_url,
        method="POST",
        speech_timeout="auto",
    )
    gather.say(question)
    response.say("I did not hear an answer. Goodbye.")

    return Response(str(response), mimetype="text/xml")


@app.post("/answer")
@twilio_webhook_only
def answer():
    transcript = request.form.get("SpeechResult", "").strip()[:2000]
    response = VoiceResponse()

    if not transcript:
        response.say("I could not hear your answer. Please try again later. Goodbye.")
        response.hangup()
        return Response(str(response), mimetype="text/xml")

    role = request.args.get("role", "the job")

    try:
        feedback = ask_claude(
            "You are a kind interview coach. Give spoken feedback in at most "
            "three short sentences: one thing the candidate did well, and one "
            "specific way to improve. Do not use bullet points.",
            f"Job role: {role}\nCandidate's answer: {transcript}",
            max_tokens=150,
        )
    except Exception:
        feedback = "I could not create feedback just now. Please try again later."

    response.say("Here is your feedback.")
    response.say(feedback)
    response.say("Thanks for practicing. Goodbye.")
    response.hangup()

    return Response(str(response), mimetype="text/xml")


@app.get("/health")
def health():
    return "App is running."
