"""Settings and model configuration (S3, S4, S5, R29)."""

from __future__ import annotations

import os

from dotenv import load_dotenv
from langchain_core.rate_limiters import InMemoryRateLimiter
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_openai import ChatOpenAI


def store_today() -> str:
    """Return the STORE_TODAY date as text, like "2026-12-21"."""
    load_dotenv()
    return os.getenv("STORE_TODAY") or "2026-12-21"


def tracing_configured() -> bool:
    """Return True when LangSmith tracing is explicitly enabled with a key."""
    load_dotenv()
    tracing = (os.getenv("LANGSMITH_TRACING") or "").strip().lower()
    key = (os.getenv("LANGSMITH_API_KEY") or "").strip()
    return tracing in {"1", "true", "yes", "on"} and bool(key)


def _requests_per_minute() -> int:
    raw = (os.getenv("REQUESTS_PER_MINUTE") or "6").strip()
    try:
        rpm = int(raw)
    except ValueError as exc:
        raise RuntimeError(
            "REQUESTS_PER_MINUTE must be a positive whole number."
        ) from exc
    if rpm <= 0:
        raise RuntimeError("REQUESTS_PER_MINUTE must be a positive whole number.")
    return rpm


def get_model():
    """Build the chat model named in MODEL with retries and a rate limiter.

    MODEL must use the form `google_genai:<model>` or `openai:<model>`.
    """
    load_dotenv()
    setting = (os.getenv("MODEL") or "").strip()
    if not setting:
        raise RuntimeError(
            "MODEL is not set. Add MODEL=google_genai:<model> or MODEL=openai:<model> to .env."
        )
    if ":" not in setting:
        raise RuntimeError(
            "MODEL must use the format provider:model-name "
            "(for example google_genai:gemini-3.1-flash-lite or openai:gpt-4o-mini)."
        )
    provider, model_name = (part.strip() for part in setting.split(":", 1))
    provider = provider.lower()
    if not model_name:
        raise RuntimeError("MODEL has no model name after the provider prefix.")

    rate_limiter = InMemoryRateLimiter(
        requests_per_second=_requests_per_minute() / 60.0
    )

    if provider == "google_genai":
        api_key = (os.getenv("GOOGLE_API_KEY") or "").strip()
        if not api_key:
            raise RuntimeError(
                "GOOGLE_API_KEY is not set. Add it to .env for google_genai models."
            )
        return ChatGoogleGenerativeAI(
            model=model_name,
            api_key=api_key,
            retries=3,
            rate_limiter=rate_limiter,
        )

    if provider == "openai":
        api_key = (os.getenv("OPENAI_API_KEY") or "").strip()
        if not api_key:
            raise RuntimeError(
                "OPENAI_API_KEY is not set. Add it to .env for openai models."
            )
        return ChatOpenAI(
            model=model_name,
            api_key=api_key,
            max_retries=3,
            rate_limiter=rate_limiter,
        )

    raise RuntimeError(
        f"Unsupported MODEL provider '{provider}'. Use google_genai:<model> or openai:<model>."
    )


if __name__ == "__main__":
    model = get_model()
    reply = model.invoke("Reply with the single word: OK")
    print(reply.content)
