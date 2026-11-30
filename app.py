import asyncio
import hmac
import logging
import os
import re
import tempfile
from functools import wraps
from urllib.parse import quote

import edge_tts
import requests
from anthropic import Anthropic
from flask import Flask, abort, redirect, request
from groq import Groq

# Create the Flask app before defining any routes.
app = Flask(__name__)
logging.basicConfig(level=logging.INFO)

# In-memory store mapping Telegram chat_id -> selected job role
# (For production multi-worker setups, store this in Redis or a database)
USER_ROLES = {}


def required_env(name):
    """Read a required environment variable or report a clear error."""
    value = os.environ.get(name, "").strip()
    if not value:
        app.logger.error("Required environment variable %s is missing.", name)
        abort(500, description=f"Server configuration is missing: {name}")
    return value


def telegram_webhook_only(function):
    """Reject webhook requests that did not come from Telegram."""
    @wraps(function)
    def wrapper(*args, **kwargs):
        expected_secret = required_env("TELEGRAM_WEBHOOK_SECRET")
        received_secret = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")

        if not hmac.compare_digest(received_secret, expected_secret):
            abort(403)

        return function(*args, **kwargs)

    return wrapper


def ask_claude(system_prompt, user_message, max_tokens=150):
    """Ask Claude for a short piece of interview coaching."""
    client = Anthropic(api_key=required_env("ANTHROPIC_API_KEY"))

    result = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=max_tokens,
        system=system_prompt,
        messages=[{"role": "user", "content": user_message}],
    )

    return result.content[0].text.strip()


def text_to_speech_file(text):
    """Convert text to an MP3 audio file using free Microsoft Edge neural TTS."""
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".mp3")
    tmp.close()

    async def _generate():
        communicate = edge_tts.Communicate(text=text, voice="en-US-AriaNeural")
        await communicate.save(tmp.name)

    asyncio.run(_generate())
    return tmp.name


def transcribe_voice_note(file_path):
    """Transcribe a Telegram .ogg voice note using Groq Whisper."""
    client = Groq(api_key=required_env("GROQ_API_KEY"))

    with open(file_path, "rb") as audio_file:
        transcription = client.audio.transcriptions.create(
            file=(os.path.basename(file_path), audio_file.read()),
            model="whisper-large-v3-turbo",
            response_format="text",
        )
    return str(transcription).strip()


def tg_api_url(method):
    token = required_env("TELEGRAM_BOT_TOKEN")
    return f"https://api.telegram.org/bot{token}/{method}"


def send_telegram_text(chat_id, text):
    requests.post(
        tg_api_url("sendMessage"),
        json={"chat_id": chat_id, "text": text},
        timeout=15,
    )


def send_telegram_voice(chat_id, text, caption=None):
    """Generate spoken audio from text and send it as a Telegram voice message."""
    audio_path = text_to_speech_file(text)
    try:
        with open(audio_path, "rb") as audio:
            data = {"chat_id": chat_id}
            if caption:
                data["caption"] = caption[:1024]
            requests.post(
                tg_api_url("sendVoice"),
                data=data,
                files={"voice": ("coach.mp3", audio, "audio/mpeg")},
                timeout=30,
            )
    finally:
        if os.path.exists(audio_path):
            os.remove(audio_path)


def download_telegram_file(file_id):
    """Download a voice file from Telegram's servers to a temp .ogg file."""
    token = required_env("TELEGRAM_BOT_TOKEN")
    res = requests.get(
        tg_api_url("getFile"), params={"file_id": file_id}, timeout=15
    ).json()
    file_path = res["result"]["file_path"]

    file_url = f"https://api.telegram.org/file/bot{token}/{file_path}"
    audio_data = requests.get(file_url, timeout=30).content

    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".ogg")
    tmp.write(audio_data)
    tmp.close()
    return tmp.name


def ask_interview_question(chat_id, role):
    """Generate an interview question and send it as a voice message."""
    try:
        question = ask_claude(
            "You are a friendly interview coach. Write exactly one short "
            "interview question for the given job role. Return only the question.",
            f"Job role: {role}",
            max_tokens=100,
        )
    except Exception:
        app.logger.exception("Claude could not create an interview question.")
        question = f"Tell me why you are interested in working as a {role}."

    spoken_intro = (
        f"Hello! This is your AI interview practice coach for the {role} role. "
        f"Here is your question: {question} "
        "Hold the microphone button in Telegram to record your answer."
    )

    send_telegram_voice(
        chat_id,
        spoken_intro,
        caption=f"🎯 Role: {role}\n\n❓ {question}\n\n🎙️ Hold the mic button to reply with a voice note.",
    )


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
            * { box-sizing: border-box; }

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
                background: #fff;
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

                .card { padding: 25px; }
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
                    Practice answering a real interview question via Telegram voice notes.
                    You’ll get quick, spoken feedback after you respond.
                </p>

                <div class="steps">
                    <div class="step">
                        <span class="step-number">1</span>
                        <span>Choose the role you’re preparing for.</span>
                    </div>
                    <div class="step">
                        <span class="step-number">2</span>
                        <span>Reply with a Telegram voice note out loud.</span>
                    </div>
                    <div class="step">
                        <span class="step-number">3</span>
                        <span>Hear one strength and one tip to improve.</span>
                    </div>
                </div>
            </section>

            <section class="card">
                <h2>Start a practice session</h2>
                <p class="card-copy">
                    Opens your AI Interview Coach directly in Telegram.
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
                        maxlength="60"
                        placeholder="For example, Product Manager"
                        required
                    >

                    <button type="submit">Open in Telegram</button>
                </form>

                <p class="privacy-note">
                    Free voice-note coaching powered by Telegram &amp; Claude.
                </p>
            </section>
        </main>
    </body>
    </html>
    """


@app.post("/start")
def start_session():
    expected_password = os.environ.get("APP_PASSWORD", "")
    entered_password = request.form.get("password", "")

    if not expected_password or not hmac.compare_digest(
        entered_password, expected_password
    ):
        abort(403)

    role = request.form.get("role", "").strip()[:60]
    if not role:
        return "Please enter a job role.", 400

    # Telegram deep-link start parameter only allows [A-Za-z0-9_-] up to 64 chars
    safe_role_slug = re.sub(r"[^A-Za-z0-9_-]+", "_", role).strip("_")[:60]
    bot_username = required_env("TELEGRAM_BOT_USERNAME").lstrip("@")

    return redirect(f"https://t.me/{bot_username}?start={quote(safe_role_slug)}")


@app.post("/telegram/webhook")
@telegram_webhook_only
def telegram_webhook():
    update = request.get_json(silent=True) or {}
    message = update.get("message")

    if not message:
        return "ok", 200

    chat_id = message["chat"]["id"]
    text = (message.get("text") or "").strip()
    voice = message.get("voice")

    # 1. Handle /start <role_slug> (from web button) or /practice <Role Name>
    if text.startswith("/start") or text.startswith("/practice"):
        parts = text.split(maxsplit=1)
        if len(parts) > 1 and parts[1].strip():
            role = parts[1].replace("_", " ").strip()[:80]
            USER_ROLES[chat_id] = role
            ask_interview_question(chat_id, role)
        else:
            send_telegram_text(
                chat_id,
                "Welcome to PracticeLab! Send /practice followed by your target role.\n"
                "Example: /practice Product Manager",
            )
        return "ok", 200

    # 2. Handle spoken voice note answer
    if voice:
        role = USER_ROLES.get(chat_id, "Product Manager")
        ogg_path = None
        try:
            ogg_path = download_telegram_file(voice["file_id"])
            transcript = transcribe_voice_note(ogg_path)
        except Exception:
            app.logger.exception("Failed to download or transcribe voice note.")
            send_telegram_text(
                chat_id,
                "I couldn't process that voice note. Please try recording it again.",
            )
            return "ok", 200
        finally:
            if ogg_path and os.path.exists(ogg_path):
                os.remove(ogg_path)

        if not transcript:
            send_telegram_text(
                chat_id, "I didn't catch any words in that recording. Please try again!"
            )
            return "ok", 200

        try:
            feedback = ask_claude(
                "You are a kind interview coach. Give spoken feedback in at most "
                "three short sentences: one thing the candidate did well, and one "
                "specific way to improve. Do not use bullet points.",
                f"Job role: {role}\nCandidate's answer: {transcript}",
                max_tokens=150,
            )
        except Exception:
            app.logger.exception("Claude could not create feedback.")
            feedback = "I could not create feedback just now. Please try again later."

        full_spoken_reply = f"Here is your feedback. {feedback}"
        caption = (
            f"🗣️ You said: \"{transcript}\"\n\n"
            f"💡 Feedback: {feedback}\n\n"
            f"Send /practice {role} for another question!"
        )
        send_telegram_voice(chat_id, full_spoken_reply, caption=caption)
        return "ok", 200

    # 3. Fallback for plain text messages
    send_telegram_text(
        chat_id,
        "Send /practice <Role> (e.g., /practice AI Product Manager) to get a question, "
        "then reply with a voice note!",
    )
    return "ok", 200


@app.get("/health")
def health():
    return "App is running.", 200
