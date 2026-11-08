import os
import re
import time

from dotenv import load_dotenv
import httpx
from google import genai
from google.genai import types

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
load_dotenv(os.path.join(_ROOT, ".env"), override=True)

# Free Gemini API key from https://aistudio.google.com/apikey  (put it in .env as GEMINI_API_KEY=...)
API_KEY = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
# Change in .env (GEMINI_MODEL=...) if you get a "model not found" error
MODEL_NAME = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")

client = None
chat_session = None


def init_ai() -> None:
    """Creates the Gemini API client (free API key) and a text-only chat session."""
    global client, chat_session
    try:
        if not API_KEY:
            print("[AI Setup Error]: GEMINI_API_KEY is missing from .env")
            return

        client = genai.Client(
            api_key=API_KEY,
            http_options=types.HttpOptions(
                timeout=12000,
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        )

        system_instruction = (
            "You are JARVIS, a voice assistant. Answer the latest question directly "
            "and concisely. Say when you are uncertain or lack current information. "
            "If speech recognition makes the request ambiguous, ask one specific "
            "clarifying question instead of guessing. Never claim to send messages. "
        )
        fast_models = {"gemini-3.8-flash", "gemini-3.7-flash"}
        thinking = (types.ThinkingConfig(thinking_level="LOW")
                    if MODEL_NAME.removeprefix("models/") in fast_models else None)

        chat_session = client.chats.create(
            model=MODEL_NAME,
            config=types.GenerateContentConfig(
                system_instruction=system_instruction,
                thinking_config=thinking,
                automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            ),
        )
        print(f"[JARVIS]: Gemini engine online ({MODEL_NAME}).")
    except Exception as e:
        print(f"[AI Setup Error]: {e}")


_quota_until = 0.0


class GeminiQuotaError(Exception):
    pass


def _ai_error_message(error):
    if isinstance(error, GeminiQuotaError):
        return "Gemini is unavailable: the API quota is exhausted. Please try again after the quota resets. Local commands still work."
    if isinstance(error, (TimeoutError, httpx.TimeoutException)):
        return "Gemini is unavailable: the request timed out. Please try again."
    if str(getattr(error, "code", "")) == "503" or "503 UNAVAILABLE" in str(error):
        return "Gemini is unavailable: Google is experiencing high demand. Please try again shortly."
    return "Gemini is unavailable: the cloud request failed. Please try again later."


def _request_with_retry(request, *args, **kwargs):
    """Retry short-lived server failures once, without stacking SDK retries."""
    global _quota_until
    if time.monotonic() < _quota_until:
        raise GeminiQuotaError("API quota cooldown is active")
    started = time.monotonic()
    for attempt in range(2):
        try:
            return request(*args, **kwargs)
        except Exception as error:
            detail = str(error)
            daily = any(token in detail.lower() for token in (
                "requests per day", "requestsperday", "per day limit", "daily quota"))
            delay_match = re.search(r"['\"]retryDelay['\"]\s*:\s*['\"]([0-9.]+)s", detail)
            delay = float(delay_match.group(1)) if delay_match else 0
            code = getattr(error, "code", None)
            quota = str(code) == "429" or "RESOURCE_EXHAUSTED" in detail.upper() or "429" in detail
            if quota and (daily or delay > 8):
                _quota_until = time.monotonic() + (delay or 3600)
                raise GeminiQuotaError(detail) from error
            temporary = str(code) in {"503", "429"}
            if code is None:
                temporary = any(token in str(error).upper() for token in
                                ("503", "429", "UNAVAILABLE", "RESOURCE_EXHAUSTED"))
            pause = max(0.5, delay)
            if not temporary or attempt or time.monotonic() - started + pause > 2:
                raise
            time.sleep(pause)


def _send_with_retry(content):
    started = time.monotonic()
    try:
        return _request_with_retry(chat_session.send_message, content)
    finally:
        print(f"[Gemini] Chat request took {time.monotonic() - started:.1f}s")


def _safe_text(response) -> str:
    """Returns response text, or empty string if the response has no text part."""
    try:
        return (response.text or "").strip()
    except Exception:
        return ""


def ask_gemini(prompt: str) -> str:
    """Answers questions without executing model-generated actions."""
    if not chat_session:
        init_ai()
        if not chat_session:
            return "Gemini engine failed to initialize. Check GEMINI_API_KEY in your .env file."

    try:
        response = _send_with_retry(prompt)

        if getattr(response, "function_calls", None):
            return "No action was taken. Use a direct JARVIS command to send messages."

        return _safe_text(response) or "I didn't get a usable answer from Gemini. Try rephrasing the question."

    except Exception as e:
        print(f"[Gemini Error]: {e}")
        return _ai_error_message(e)


def generate_draft(topic_prompt: str) -> str:
    """Generates a clean message draft using single-shot generation."""
    global client
    if not client:
        init_ai()
        if not client:
            return "Gemini engine failed to initialize."

    try:
        response = _request_with_retry(
            client.models.generate_content,
            model=MODEL_NAME,
            contents=f"Draft a concise, professional message for: {topic_prompt}",
            config=types.GenerateContentConfig(
                automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
                system_instruction=(
                    "Generate only the raw message body. Keep it ready to send directly "
                    "without subject lines, bracketed placeholders, or formal sign-offs."
                ),
            ),
        )
        return (response.text or "").strip() or "I could not draft that message."
    except Exception as e:
        print(f"[Gemini Draft Error]: {e}")
        return _ai_error_message(e)


def ask_gemini_with_image(prompt: str, image_bytes: bytes, mime_type: str = "image/jpeg") -> str:
    """Sends a picture (for example a screenshot) plus a question to Gemini and returns a short spoken answer."""
    global client
    if not client:
        init_ai()
        if not client:
            return "Gemini engine failed to initialize. Check GEMINI_API_KEY in your .env file."

    try:
        response = _request_with_retry(
            client.models.generate_content,
            model=MODEL_NAME,
            contents=[types.Part.from_bytes(data=image_bytes, mime_type=mime_type), prompt],
            config=types.GenerateContentConfig(
                automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
                system_instruction=(
                    "You are JARVIS, a voice assistant. Reply in at most four short spoken sentences. "
                    "Use plain text only: no markdown, no bullet points, no code blocks."
                ),
            ),
        )
        return (response.text or "").strip() or "I could not make sense of the picture."
    except Exception as e:
        print(f"[Gemini Image Error]: {e}")
        return _ai_error_message(e)

