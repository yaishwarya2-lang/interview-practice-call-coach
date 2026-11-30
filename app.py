import asyncio
import hmac
import logging
import os
import secrets
import tempfile
from functools import wraps
from urllib.parse import quote

import edge_tts
import requests
from anthropic import Anthropic
from flask import Flask, abort, redirect, request
from groq import Groq


app = Flask(__name__)
logging.basicConfig(level=logging.INFO)

# Temporary role selections for users opening Telegram from the webpage.
PENDING_SESSIONS = {}

# The selected role for each Telegram chat.
USER_ROLES = {}


def required_env(name):
    """Read a required environment variable."""
    value = os.environ.get(name, "").strip()
    if not value:
        app.logger.error("Required environment variable %s is missing.", name)
        abort(500, description=f"Server configuration is missing: {name}")
    return value


def telegram_webhook_only(function):
    """Verify that webhook requests contain Telegram's secret header."""
    @wraps(function)
    def wrapper(*args, **kwargs):
        expected_secret = required_env("TELEGRAM_WEBHOOK_SECRET")
        received_secret = request.headers.get(
            "X-Telegram-Bot-Api-Secret-Token", ""
        )

        if not hmac.compare_digest(received_secret, expected_secret):
            abort(403)

        return function(*args, **kwargs)

    return wrapper


def ask_claude(system_prompt, user_message, max_tokens=150):
    """Ask Claude for an interview question or feedback."""
    client = Anthropic(api_key=required_env("ANTHROPIC_API_KEY"))

    result = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=max_tokens,
        system=system_prompt,
        messages=[{"role": "user", "content": user_message}],
    )

    return result.content[0].text.strip()


def text_to_speech_file(text):
    """Convert text to an MP3 file."""
    temp_file = tempfile.NamedTemporaryFile(delete=False, suffix=".mp3")
    temp_file.close()

    async def generate_audio():
        speech = edge_tts.Communicate(
            text=text,
            voice="en-US-AriaNeural",
        )
        await speech.save(temp_file.name)

    asyncio.run(generate_audio())
    return temp_file.name


def transcribe_voice_note(file_path):
    """Convert a Telegram voice note to text using Groq."""
    client = Groq(api_key=required_env("GROQ_API_KEY"))

    with open(file_path, "rb") as audio_file:
        transcription = client.audio.transcriptions.create(
            file=(os.path.basename(file_path), audio_file.read()),
            model="whisper-large-v3-turbo",
            response_format="text",
        )

    return str(transcription).strip()


def telegram_api_url(method):
    """Build a Telegram Bot API URL."""
    token = required_env("TELEGRAM_BOT_TOKEN")
    return f"https://api.telegram.org/bot{token}/{method}"


def send_telegram_text(chat_id, text):
    """Send a text message to a Telegram chat."""
    response = requests.post(
        telegram_api_url("sendMessage"),
        json={"chat_id": chat_id, "text": text},
        timeout=15,
    )
    response.raise_for_status()


def send_telegram_voice(chat_id, text, caption=None):
    """Convert text to speech and send it to Telegram."""
    audio_path = text_to_speech_file(text)

    try:
        with open(audio_path, "rb") as audio_file:
            data = {"chat_id": chat_id}

            if caption:
                data["caption"] = caption[:1024]

            response = requests.post(
                telegram_api_url("sendVoice"),
                data=data,
                files={
                    "voice": ("coach.mp3", audio_file, "audio/mpeg")
                },
                timeout=30,
            )
            response.raise_for_status()
    finally:
        if os.path.exists(audio_path):
            os.remove(audio_path)


def download_telegram_file(file_id):
    """Download a voice note from Telegram to a temporary file."""
    token = required_env("TELEGRAM_BOT_TOKEN")

    response = requests.get(
        telegram_api_url("getFile"),
        params={"file_id": file_id},
        timeout=15,
    )
    response.raise_for_status()

    result = response.json()
    if not result.get("ok"):
        raise RuntimeError("Telegram could not provide the voice note file.")

    telegram_file_path = result["result"]["file_path"]
    file_url = (
        f"https://api.telegram.org/file/bot{token}/{telegram_file_path}"
    )

    audio_response = requests.get(file_url, timeout=30)
    audio_response.raise_for_status()

    temp_file = tempfile.NamedTemporaryFile(delete=False, suffix=".ogg")
    temp_file.write(audio_response.content)
    temp_file.close()

    return temp_file.name


def send_interview_question(chat_id, role):
    """Create and send one interview question as a Telegram voice note."""
    try:
        question = ask_claude(
            "You are a friendly interview coach. Write exactly one short "
            "interview question for the given job role. Return only the question.",
            f"Job role: {role}",
            max_tokens=100,
        )
    except Exception:
        app.logger.exception("Claude could not create an interview question.")
        question = f"Why are you interested in working as a {role}?"

    spoken_text = (
        f"Hello! Your interview practice for {role} is starting. "
        f"Here is your question: {question} "
        "Please reply with a voice note in Telegram."
    )

    caption = (
        f"🎯 Role: {role}\n\n"
        f"❓ {question}\n\n"
        "🎙️ Reply with a voice note to answer."
    )

    send_telegram_voice(chat_id, spoken_text, caption=caption)


@app.get("/")
def home():
    """Show the PracticeLab landing page and role form."""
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
            }

            .brand-mark {
                width: 38px;
                height: 38px;
                display: grid;
                place-items: center;
                border-radius: 12px;
                color: white;
                background: linear-gradient(135deg, #4f46e5, #7c3aed);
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
                    Practice answering an interview question via Telegram
                    voice notes. You’ll get spoken feedback after you respond.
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
                <h2>Start a practice session</h2>
                <p class="card-copy">
                    Choose a role, then continue in Telegram.
                </p>

                <form method="post" action="/start">
                    <label for="role">What role are you interviewing for?</label>
                    <input
                        id="role"
                        name="role"
                        type="text"
                        maxlength="80"
                        placeholder="For example, Product Manager"
                        required
                    >

                    <button type="submit">Continue to Telegram</button>
                </form>

                <p class="privacy-note">
                    Telegram will open your bot chat. Tap Start to begin.
                </p>
            </section>
        </main>
    </body>
    </html>
    """


@app.post("/start")
def start_from_ui():
    """Save the selected role briefly and redirect the user to Telegram."""
    role = request.form.get("role", "").strip()[:80]
    if not role:
        return "Please enter a job role.", 400

    bot_username = required_env("TELEGRAM_BOT_USERNAME").lstrip("@")
    token = secrets.token_urlsafe(8)
    PENDING_SESSIONS[token] = role

    telegram_link = (
        f"https://t.me/{quote(bot_username)}?start={quote(token)}"
    )
    return redirect(telegram_link, code=302)


@app.post("/telegram/webhook")
@telegram_webhook_only
def telegram_webhook():
    """Handle Telegram /start messages and voice-note answers."""
    update = request.get_json(silent=True) or {}
    message = update.get("message")

    if not message:
        return "ok", 200

    chat_id = str(message["chat"]["id"])
    text = (message.get("text") or "").strip()
    voice = message.get("voice")

    # User started the bot, possibly using a token from the web page.
    if text == "/start" or text.startswith("/start "):
        parts = text.split(maxsplit=1)
        token = parts[1].strip() if len(parts) > 1 else ""

        role = PENDING_SESSIONS.pop(token, None)
        if not role:
            role = USER_ROLES.get(chat_id, "Product Manager")

        USER_ROLES[chat_id] = role
        send_interview_question(chat_id, role)
        return "ok", 200

    # User submitted a voice-note answer.
    if voice:
        role = USER_ROLES.get(chat_id, "Product Manager")
        audio_path = None

        try:
            audio_path = download_telegram_file(voice["file_id"])
            transcript = transcribe_voice_note(audio_path)
        except Exception:
            app.logger.exception("Could not process Telegram voice note.")
            send_telegram_text(
                chat_id,
                "I couldn't process that voice note. Please try recording it again.",
            )
            return "ok", 200
        finally:
            if audio_path and os.path.exists(audio_path):
                os.remove(audio_path)

        if not transcript:
            send_telegram_text(
                chat_id,
                "I didn't catch any words in that recording. Please try again.",
            )
            return "ok", 200

        try:
            feedback = ask_claude(
                "You are a kind interview coach. Give spoken feedback in at "
                "most three short sentences: one thing the candidate did well "
                "and one specific way to improve. Do not use bullet points.",
                f"Job role: {role}\nCandidate's answer: {transcript}",
                max_tokens=150,
            )
        except Exception:
            app.logger.exception("Claude could not create feedback.")
            feedback = (
                "I could not create feedback just now. Please try again later."
            )

        send_telegram_voice(
            chat_id,
            f"Here is your feedback. {feedback}",
            caption=f"🗣️ You said: {transcript}\n\n💡 Feedback: {feedback}",
        )
        return "ok", 200

    send_telegram_text(
        chat_id,
        "Please reply with a voice note to answer, or return to the webpage "
        "to start a new practice session.",
    )
    return "ok", 200


@app.get("/health")
def health():
    """Health check endpoint for Render."""
    return "App is running.", 200
