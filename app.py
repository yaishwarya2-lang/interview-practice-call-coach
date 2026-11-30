import hmac
import os
from functools import wraps
from urllib.parse import urlencode

from anthropic import Anthropic
from flask import Flask, Response, abort, request
from twilio.request_validator import RequestValidator
from twilio.rest import Client
from twilio.twiml.voice_response import VoiceResponse, Gather

## UI CODE
@app.get("/")
def home():
    return """
    <!doctype html>
    <html lang="en">
    <head>
        <meta charset="utf-8">
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <title>Interview Practice Coach</title>
        <style>
            * {
                box-sizing: border-box;
            }

            body {
                margin: 0;
                min-height: 100vh;
                font-family: Inter, ui-sans-serif, system-ui, -apple-system,
                    BlinkMacSystemFont, "Segoe UI", sans-serif;
                color: #172033;
                background:
                    radial-gradient(ellipse at 12% 10%, #dbeafe 0, transparent 35%),
                    radial-gradient(ellipse at 90% 85%, #ede9fe 0, transparent 32%),
                    #f8fafc;
            }

            .topbar {
                max-width: 1080px;
                margin: 0 auto;
                padding: 28px 24px;
                display: flex;
                align-items: center;
                gap: 12px;
                font-weight: 700;
                letter-spacing: -0.02em;
            }

            .brand-mark {
                width: 38px;
                height: 38px;
                display: grid;
                place-items: center;
                border-radius: 12px;
                color: white;
                background: linear-gradient(135deg, #4f46e5, #7c3aed);
                box-shadow: 0 6px 16px #4f46e533;
            }

            main {
                width: min(1080px, 100%);
                margin: 0 auto;
                padding: 42px 24px 80px;
                display: grid;
                grid-template-columns: 1.05fr 0.95fr;
                gap: 64px;
                align-items: center;
            }

            .eyebrow {
                display: inline-block;
                margin-bottom: 18px;
                padding: 7px 11px;
                border: 1px solid #c7d2fe;
                border-radius: 999px;
                color: #4338ca;
                background: #eef2ff;
                font-size: 12px;
                font-weight: 700;
                letter-spacing: 0.06em;
                text-transform: uppercase;
            }

            h1 {
                max-width: 540px;
                margin: 0;
                font-size: clamp(38px, 6vw, 62px);
                line-height: 1.04;
                letter-spacing: -0.055em;
            }

            .intro {
                max-width: 500px;
                margin: 22px 0 28px;
                color: #596579;
                font-size: 17px;
                line-height: 1.7;
            }

            .steps {
                display: grid;
                gap: 14px;
                color: #475569;
                font-size: 14px;
            }

            .step {
                display: flex;
                gap: 11px;
                align-items: center;
            }

            .step-number {
                width: 25px;
                height: 25px;
                flex: 0 0 25px;
                display: grid;
                place-items: center;
                border-radius: 50%;
                color: #4338ca;
                background: #e0e7ff;
                font-size: 12px;
                font-weight: 700;
            }

            .card {
                padding: 32px;
                border: 1px solid #e5eaf2;
                border-radius: 22px;
                background: #ffffff;
                box-shadow: 0 24px 70px #1e293b12;
            }

            .card h2 {
                margin: 0;
                font-size: 22px;
                letter-spacing: -0.03em;
            }

            .card-copy {
                margin: 8px 0 24px;
                color: #687386;
                font-size: 14px;
                line-height: 1.6;
            }

            label {
                display: block;
                margin: 18px 0 8px;
                color: #344054;
                font-size: 13px;
                font-weight: 650;
            }

            input {
                width: 100%;
                min-height: 48px;
                padding: 0 14px;
                border: 1px solid #d7deea;
                border-radius: 10px;
                outline: none;
                background: #fff;
                color: #172033;
                font: inherit;
                transition: border-color 150ms, box-shadow 150ms;
            }

            input::placeholder {
                color: #9aa4b2;
            }

            input:focus {
                border-color: #6366f1;
                box-shadow: 0 0 0 4px #6366f11c;
            }

            button {
                width: 100%;
                min-height: 50px;
                margin-top: 24px;
                border: 0;
                border-radius: 11px;
                color: white;
                background: linear-gradient(135deg, #4f46e5, #6d28d9);
                font: inherit;
                font-weight: 700;
                cursor: pointer;
                box-shadow: 0 8px 18px #4f46e533;
                transition: transform 150ms, box-shadow 150ms;
            }

            button:hover {
                transform: translateY(-1px);
                box-shadow: 0 11px 22px #4f46e540;
            }

            .privacy-note {
                margin: 16px 0 0;
                color: #7b8494;
                font-size: 12px;
                line-height: 1.6;
                text-align: center;
            }

            @media (max-width: 760px) {
                main {
                    grid-template-columns: 1fr;
                    gap: 34px;
                    padding-top: 22px;
                }

                .card {
                    padding: 25px;
                }
            }
        </style>
    </head>
    <body>
        <header class="topbar">
            <span class="brand-mark" aria-hidden="true">✦</span>
            <span>PracticeLab</span>
        </header>

        <main>
            <section>
                <span class="eyebrow">AI interview practice</span>
                <h1>Get ready for your next interview.</h1>
                <p class="intro">
                    Practice answering a real interview question by phone.
                    You’ll get quick, useful feedback after you respond.
                </p>

                <div class="steps">
                    <div class="step">
                        <span class="step-number">1</span>
                        <span>Choose the role you’re preparing for.</span>
                    </div>
                    <div class="step">
                        <span class="step-number">2</span>
                        <span>Answer one question out loud.</span>
                    </div>
                    <div class="step">
                        <span class="step-number">3</span>
                        <span>Hear one strength and one tip to improve.</span>
                    </div>
                </div>
            </section>

            <section class="card">
                <h2>Start a practice call</h2>
                <p class="card-copy">
                    The call will go to the test phone configured for this app.
                </p>

                <form method="post" action="/start">
                    <label for="password">App password</label>
                    <input
                        id="password"
                        name="password"
                        type="password"
                        autocomplete="current-password"
                        placeholder="Enter your app password"
                        required
                    >

                    <label for="role">What role are you interviewing for?</label>
                    <input
                        id="role"
                        name="role"
                        type="text"
                        maxlength="80"
                        placeholder="For example, Product Manager"
                        required
                    >

                    <button type="submit">Call me</button>
                </form>

                <p class="privacy-note">
                    Use your own verified test number. This prototype is for practice calls.
                </p>
            </section>
        </main>
    </body>
    </html>
    """


## MAIN LOGIC
app = Flask(__name__)


def public_url(path):
    """Build a public URL that Twilio can reach."""
    base = os.environ["PUBLIC_BASE_URL"].rstrip("/")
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
