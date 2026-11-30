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

# ==============================================================================
# 1. APP & IN-MEMORY STATE SETUP
# ==============================================================================
app = Flask(__name__)
logging.basicConfig(level=logging.INFO)

# Stores short-lived deep-link tokens created when someone clicks "Call me" on the web UI.
# Maps: token -> job_role (e.g., "abc123..." -> "Product Manager")
PENDING_SESSIONS = {}

# Remembers the latest job role for a Telegram chat_id once they connect or send a voice note.
# Maps: chat_id (str) -> job_role
USER_ROLES = {}


# ==============================================================================
# 2. ENVIRONMENT & SECURITY HELPERS
# ==============================================================================
def required_env(name):
    """Fetch a required environment variable from Render; fail with 500 if missing."""
    value = os.environ.get(name, "").strip()
    if not value:
        app.logger.error("Required environment variable %s is missing.", name)
        abort(500, description=f"Server configuration is missing: {name}")
    return value


def telegram_webhook_only(function):
    """Decorator that verifies Telegram's secret header before processing webhook updates."""
    @wraps(function)
    def wrapper(*args, **kwargs):
        expected_secret = required_env("TELEGRAM_WEBHOOK_SECRET")
        received_secret = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
        # hmac.compare_digest prevents timing attacks during secret comparison
        if not hmac.compare_digest(received_secret, expected_secret):
            abort(403)
        return function(*args, **kwargs)

    return wrapper


# ==============================================================================
# 3. AI & AUDIO PIPELINE (CLAUDE + EDGE TTS + GROQ WHISPER)
# ==============================================================================
def ask_claude(system_prompt, user_message, max_tokens=150):
    """Send a prompt to Claude and return the text response."""
    client = Anthropic(api_key=required_env("ANTHROPIC_API_KEY"))
    result = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=max_tokens,
        system=system_prompt,
        messages=[{"role": "user", "content": user_message}],
    )
    return result.content[0].text.strip()


def text_to_speech_file(text):
    """Convert text into a temporary MP3 file using Microsoft Edge TTS."""
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".mp3")
    tmp.close()

    async def _generate():
        communicate = edge_tts.Communicate(text=text, voice="en-US-AriaNeural")
        await communicate.save(tmp.name)

    # edge_tts is async, so asyncio.run executes it inside Flask's sync request handler
    asyncio.run(_generate())
    return tmp.name


def transcribe_voice_note(file_path):
    """Transcribe an audio/voice file into text using Groq Whisper."""
    client = Groq(api_key=required_env("GROQ_API_KEY"))
    with open(file_path, "rb") as audio_file:
        transcription = client.audio.transcriptions.create(
            file=(os.path.basename(file_path), audio_file.read()),
            model="whisper-large-v3-turbo",
            response_format="text",
        )
    return str(transcription).strip()


# ==============================================================================
# 4. TELEGRAM BOT API HELPERS
# ==============================================================================
def tg_api_url(method):
    """Build the Telegram Bot API endpoint URL for a given method."""
    token = required_env("TELEGRAM_BOT_TOKEN")
    return f"https://api.telegram.org/bot{token}/{method}"


def send_telegram_text(chat_id, text):
    """Send a plain text message to a Telegram chat."""
    res = requests.post(
        tg_api_url("sendMessage"),
        json={"chat_id": chat_id, "text": text},
        timeout=15,
    )
    res.raise_for_status()


def send_telegram_voice(chat_id, text, caption=None):
    """Generate spoken audio from `text` and send it as a Telegram voice message."""
    audio_path = text_to_speech_file(text)
    try:
        with open(audio_path, "rb") as audio:
            data = {"chat_id": chat_id}
            if caption:
                # Telegram voice captions have a 1024-character limit
                data["caption"] = caption[:1024]
            res = requests.post(
                tg_api_url("sendVoice"),
                data=data,
                files={"voice": ("coach.mp3", audio, "audio/mpeg")},
                timeout=30,
            )
            res.raise_for_status()
    finally:
        # Always clean up temporary audio files from disk
        if os.path.exists(audio_path):
            os.remove(audio_path)


def download_telegram_file(file_id):
    """Download a Telegram voice note file by `file_id` to a temporary .ogg file."""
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


def dispatch_question_to_telegram(chat_id, role):
    """Generate a role-specific interview question with Claude and send it via voice note."""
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

    spoken = (
        f"Hello! Your interview practice session for {role} is starting now. "
        f"Here is your question: {question} "
        "Please reply with a voice note in Telegram."
    )
    caption = (
        f"🎯 Role: {role}\n\n"
        f"❓ {question}\n\n"
        f"🎙️ Hold the mic button and send a voice note to answer."
    )
    send_telegram_voice(chat_id, spoken, caption=caption)


# ==============================================================================
# 5. WEB UI & DEEP-LINK TRIGGER ROUTES
# ==============================================================================
@app.get("/")
def home():
    """Render the PracticeLab landing page and form (password + role only)."""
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
                    Clicking Call me opens Telegram so you can start your practice session.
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
                    Telegram will open your bot chat where you tap Start to begin.
                </p>
            </section>
        </main>
    </body>
    </html>
    """


@app.post("/start")
def start_from_ui():
    """Validate password, save the chosen role under a token, and redirect to Telegram."""
    expected_password = os.environ.get("APP_PASSWORD", "")
    entered_password = request.form.get("password", "")

    if not expected_password or not hmac.compare_digest(
        entered_password, expected_password
    ):
        abort(403)

    role = request.form.get("role", "").strip()[:80]
    if not role:
        return "Please enter a job role.", 400

    bot_username = required_env("TELEGRAM_BOT_USERNAME").lstrip("@")
    token = secrets.token_urlsafe(8)
    PENDING_SESSIONS[token] = role

    # Redirecting to t.me/<bot>?start=<token> opens the bot chat and shows Start
    tg_deep_link = f"https://t.me/{quote(bot_username)}?start={quote(token)}"
    return redirect(tg_deep_link, code=302)


# ==============================================================================
# 6. TELEGRAM WEBHOOK HANDLER & HEALTH CHECK
# ==============================================================================
@app.post("/telegram/webhook")
@telegram_webhook_only
def telegram_webhook():
    """Receive incoming Telegram updates (/start with optional token, or voice notes)."""
    update = request.get_json(silent=True) or {}
    message = update.get("message")
    if not message:
        return "ok", 200

    chat_id = str(message["chat"]["id"])
    text = (message.get("text") or "").strip()
    voice = message.get("voice")

    # Case 1: User tapped Start (either plain /start or /start <token> from the web UI)
    if text == "/start" or text.startswith("/start "):
        parts = text.split(maxsplit=1)
        payload = parts[1].strip() if len(parts) > 1 else ""
        role = PENDING_SESSIONS.pop(payload, None) or USER_ROLES.get(
            chat_id, "Product Manager"
        )
        USER_ROLES[chat_id] = role
        dispatch_question_to_telegram(chat_id, role)
        return "ok", 200

    # Case 2: User sent a voice note answer -> transcribe -> get Claude feedback -> reply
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

        send_telegram_voice(
            chat_id,
            f"Here is your feedback. {feedback}",
            caption=f"🗣️ You said: \"{transcript}\"\n\n💡 Feedback: {feedback}",
        )
        return "ok", 200

    # Case 3: User sent plain text instead of a voice note
    send_telegram_text(
        chat_id,
        "Please reply with a voice note to answer your current question, "
        "or click 'Call me' on the web page to start a new one.",
    )
    return "ok", 200


@app.get("/health")
def health():
    """Simple health check endpoint for Render."""
    return "App is running.", 200
