"""Settings and model configuration (S3, S4, S5, R29, P3)."""

from __future__ import annotations

import os
import sys
from typing import Any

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


def _positive_int(name: str, default: str) -> int:
    raw = (os.getenv(name) or default).strip()
    try:
        value = int(raw)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be a positive whole number.") from exc
    if value <= 0:
        raise RuntimeError(f"{name} must be a positive whole number.")
    return value


def _requests_per_minute() -> int:
    return _positive_int("REQUESTS_PER_MINUTE", "6")


def embedding_model() -> str:
    """Return the EMBEDDING_MODEL setting (provider-prefixed or plain)."""
    load_dotenv()
    return (os.getenv("EMBEDDING_MODEL") or "gemini-embedding-001").strip()


def embedding_dim() -> int:
    """Return the EMBEDDING_DIM setting as a positive whole number."""
    load_dotenv()
    return _positive_int("EMBEDDING_DIM", "768")


def pinecone_api_key() -> str:
    """Return the PINECONE_API_KEY setting (never printed or logged)."""
    load_dotenv()
    return (os.getenv("PINECONE_API_KEY") or "").strip()


def pinecone_index() -> str:
    """Return the Pinecone index name for the help center (K4)."""
    load_dotenv()
    return (os.getenv("PINECONE_INDEX") or "quickbasket-help").strip() or "quickbasket-help"


def pinecone_namespace() -> str:
    """Return the Pinecone namespace that holds the help center chunks (K4)."""
    load_dotenv()
    return (os.getenv("PINECONE_NAMESPACE") or "quickbasket_help").strip() or "quickbasket_help"


def pinecone_cloud() -> str:
    """Return the Pinecone cloud used when creating a new index."""
    load_dotenv()
    return (os.getenv("PINECONE_CLOUD") or "aws").strip() or "aws"


def pinecone_region() -> str:
    """Return the Pinecone region used when creating a new index."""
    load_dotenv()
    return (os.getenv("PINECONE_REGION") or "us-east-1").strip() or "us-east-1"


def min_score() -> float:
    """Return the MIN_SCORE search cutoff (K7)."""
    load_dotenv()
    raw = (os.getenv("MIN_SCORE") or "0.6").strip()
    try:
        return float(raw)
    except ValueError as exc:
        raise RuntimeError("MIN_SCORE must be a number.") from exc


def db_path() -> str:
    """Return the SQLite file path for tickets and refunds (T1)."""
    load_dotenv()
    return (os.getenv("DB_PATH") or "db/quickbasket.db").strip() or "db/quickbasket.db"


def frontend_origin() -> str:
    """Return the browser origin allowed to call the backend (A10)."""
    load_dotenv()
    return (os.getenv("FRONTEND_ORIGIN") or "http://localhost:3000").strip() or "http://localhost:3000"


def max_messages_per_10_min() -> int:
    """Return the per-customer chat message cap for 10 minutes (G15)."""
    load_dotenv()
    return _positive_int("MAX_MESSAGES_PER_10_MIN", "20")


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


class _FastEmbedEmbeddings:
    """Small optional FastEmbed wrapper used only when fastembed is installed.

    Never imports `langchain-community` (it is being shut down).
    """

    def __init__(self, model_name: str) -> None:
        try:
            from fastembed import TextEmbedding
        except ImportError as exc:  # pragma: no cover - optional dependency
            raise RuntimeError(
                "FastEmbed embeddings need the optional `fastembed` package. "
                "Install it or choose another EMBEDDING_MODEL."
            ) from exc
        self._model = TextEmbedding(model_name=model_name)

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [list(vector) for vector in self._model.embed(list(texts))]

    def embed_query(self, text: str) -> list[float]:
        return self.embed_documents([text])[0]


def get_embeddings() -> Any:
    """Build the embedding model from the settings (K3, G18).

    EMBEDDING_MODEL can be:
    - `openai:<model>` (for example `openai:text-embedding-3-small`) using OPENAI_API_KEY
    - `fastembed:<model>` using the optional fastembed package
    - `gemini-embedding-001` / `google_genai:<model>` using GOOGLE_API_KEY
    EMBEDDING_DIM is passed as the embedding size so the index and queries match.
    """
    load_dotenv()
    setting = embedding_model()
    dim = embedding_dim()
    lower = setting.lower()

    if lower.startswith("openai:"):
        model_name = setting.split(":", 1)[1].strip() or "text-embedding-3-small"
        api_key = (os.getenv("OPENAI_API_KEY") or "").strip()
        if not api_key:
            raise RuntimeError(
                "OPENAI_API_KEY is not set. Add it to .env for OpenAI embeddings."
            )
        from langchain_openai import OpenAIEmbeddings

        return OpenAIEmbeddings(
            model=model_name,
            openai_api_key=api_key,
            dimensions=dim,
        )

    if lower.startswith("fastembed:"):
        model_name = setting.split(":", 1)[1].strip()
        return _FastEmbedEmbeddings(model_name)

    if lower.startswith("google_genai:"):
        model_name = setting.split(":", 1)[1].strip()
    elif lower.startswith("gemini:"):
        model_name = setting.split(":", 1)[1].strip()
    else:
        model_name = setting
    api_key = (os.getenv("GOOGLE_API_KEY") or "").strip()
    if not api_key:
        raise RuntimeError(
            "GOOGLE_API_KEY is not set for Gemini embeddings. Add it to .env or set "
            "EMBEDDING_MODEL=openai:text-embedding-3-small with OPENAI_API_KEY."
        )
    from langchain_google_genai import GoogleGenerativeAIEmbeddings

    return GoogleGenerativeAIEmbeddings(
        model=model_name,
        google_api_key=api_key,
        output_dimensionality=dim,
    )


def get_vector_client() -> Any:
    """Build the Pinecone client from the settings (K4, G18).

    Uses PINECONE_API_KEY; the index name and namespace come from
    PINECONE_INDEX and PINECONE_NAMESPACE.
    """
    load_dotenv()
    api_key = pinecone_api_key()
    if not api_key:
        raise RuntimeError(
            "PINECONE_API_KEY is not set. Add it to .env for the Pinecone help center."
        )
    from pinecone import Pinecone

    return Pinecone(api_key=api_key)


def rag_check(output: Any = print) -> None:
    """Print one embedding length and "Pinecone OK" without printing keys (P3)."""
    embeddings = get_embeddings()
    vector = embeddings.embed_query("QuickBasket help center check")
    output(len(vector))
    client = get_vector_client()
    index_name = pinecone_index()
    if hasattr(client, "has_index") and not client.has_index(index_name):
        output(f"Index {index_name} is not created yet. Run `python -m copilot.cli rebuild-index`.")
    output("Pinecone OK")


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for `python -m copilot.config [rag]`."""
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] == "rag":
        try:
            rag_check()
        except Exception as exc:  # noqa: BLE001
            print(f"RAG check failed: {exc}")
            return 1
        return 0
    try:
        model = get_model()
        reply = model.invoke("Reply with the single word: OK")
    except Exception as exc:  # noqa: BLE001
        print(f"Configuration error: {exc}")
        return 1
    print(reply.content)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
