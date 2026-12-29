"""Help center knowledge base: pages, chunks, Pinecone index and search (K1-K8)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from langchain_core.documents import Document

HELP_ERROR_MESSAGE = (
    "The help center is not available right now. Please try again later."
)


def load_help_pages(folder: str = "data/help") -> list[Document]:
    """Load one LangChain Document per Markdown help page (K1).

    Metadata has `file` (like `07-refund-policy.md`) and `title` (the `# ` heading).
    """
    directory = Path(folder)
    pages: list[Document] = []
    for path in sorted(directory.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        title = ""
        for line in text.splitlines():
            match = re.match(r"^#\s+(.+?)\s*$", line)
            if match:
                title = match.group(1).strip()
                break
        if not title:
            title = path.stem
        pages.append(
            Document(
                page_content=text,
                metadata={"file": path.name, "title": title},
            )
        )
    return pages


def _split_text(text: str, max_chars: int, overlap: int) -> list[str]:
    """Split long text into chunks of at most max_chars with a small overlap."""
    text = text.strip()
    if not text:
        return []
    if len(text) <= max_chars:
        return [text]
    overlap = max(0, min(overlap, max_chars - 1))
    chunks: list[str] = []
    start = 0
    length = len(text)
    while start < length:
        end = min(length, start + max_chars)
        if end < length:
            newline_cut = text.rfind("\n", start + 1, end)
            space_cut = text.rfind(" ", start + 1, end)
            cut = newline_cut if newline_cut != -1 else space_cut
            if cut > start + max_chars // 2:
                end = cut + 1
        chunks.append(text[start:end])
        if end >= length:
            break
        next_start = end - overlap
        if next_start <= start:
            next_start = start + 1
        start = next_start
    return chunks


def split_pages(
    pages: list[Document], max_chars: int = 800, overlap: int = 100
) -> list[Document]:
    """Split pages at `## ` headings, then by size with a small overlap (K2).

    Each chunk keeps `file`, `title`, `heading` and `source` = "Title › Heading".
    """
    chunks: list[Document] = []
    for page in pages:
        meta = page.metadata or {}
        file_name = str(meta.get("file", ""))
        title = str(meta.get("title", ""))
        lines = (page.page_content or "").splitlines()

        preamble: list[str] = []
        sections: list[tuple[str, str]] = []
        current_heading: str | None = None
        current_lines: list[str] = []
        seen_heading = False

        for line in lines:
            heading_match = re.match(r"^##\s+(.+?)\s*$", line)
            if heading_match:
                if current_heading is not None:
                    sections.append((current_heading, "\n".join(current_lines).strip()))
                elif not seen_heading:
                    preamble_text = "\n".join(preamble).strip()
                    if preamble_text:
                        sections.append((title, preamble_text))
                seen_heading = True
                current_heading = heading_match.group(1).strip()
                current_lines = []
            elif current_heading is not None:
                current_lines.append(line)
            else:
                if not re.match(r"^#\s+", line):
                    preamble.append(line)

        if current_heading is not None:
            sections.append((current_heading, "\n".join(current_lines).strip()))
        elif not sections:
            body = "\n".join(preamble).strip()
            if body:
                sections.append((title, body))

        if not sections:
            sections = [(title, page.page_content or "")]

        for heading, body in sections:
            if not body.strip():
                continue
            source = f"{title} › {heading}" if heading else title
            for piece in _split_text(body, max_chars=max_chars, overlap=overlap):
                chunks.append(
                    Document(
                        page_content=piece,
                        metadata={
                            "file": file_name,
                            "title": title,
                            "heading": heading,
                            "source": source,
                        },
                    )
                )
    return chunks


def _embedding_dimension(embeddings: Any, chunks: list[Document]) -> int:
    if chunks:
        probe = embeddings.embed_documents([chunks[0].page_content])
    else:
        probe = [embeddings.embed_query("dimension check")]
    if not probe or not probe[0]:
        raise RuntimeError("The embedding model returned no numbers.")
    return len(probe[0])


def _field(item: Any, name: str, default: Any = None) -> Any:
    """Read a field from a dict or a Pinecone response object."""
    if isinstance(item, dict):
        return item.get(name, default)
    return getattr(item, name, default)


def _index(client: Any, index_name: str) -> Any:
    """Return the Pinecone index object (or a fake that acts as one)."""
    if hasattr(client, "Index"):
        return client.Index(index_name)
    return client


def _ensure_index(client: Any, index_name: str, dimension: int) -> Any:
    """Create the Pinecone index when the client supports check/create."""
    if hasattr(client, "has_index") and hasattr(client, "create_index"):
        if not client.has_index(index_name):
            from pinecone import ServerlessSpec

            from copilot import config as copilot_config

            client.create_index(
                name=index_name,
                dimension=dimension,
                metric="cosine",
                spec=ServerlessSpec(
                    cloud=copilot_config.pinecone_cloud(),
                    region=copilot_config.pinecone_region(),
                ),
            )
    return _index(client, index_name)


def build_index(
    client: Any,
    embeddings: Any,
    index_name: str = "quickbasket-help",
    namespace: str = "quickbasket_help",
    folder: str = "data/help",
    collection: str | None = None,
) -> dict[str, int]:
    """Clear and rebuild the Pinecone namespace with every chunk (K3-K5)."""
    if collection is not None:
        index_name = collection
    try:
        pages = load_help_pages(folder)
        chunks = split_pages(pages)
        texts = [chunk.page_content for chunk in chunks]
        vectors = embeddings.embed_documents(texts) if texts else []
        dim = len(vectors[0]) if vectors else _embedding_dimension(embeddings, chunks)
        index = _ensure_index(client, index_name, dim)
        try:
            index.delete(delete_all=True, namespace=namespace)
        except Exception:  # noqa: BLE001 - a new namespace may not exist yet
            pass
        if chunks:
            records = [
                {
                    "id": f"chunk-{position}",
                    "values": [float(value) for value in vectors[position]],
                    "metadata": {
                        "page_content": chunk.page_content,
                        "file": str(chunk.metadata.get("file", "")),
                        "title": str(chunk.metadata.get("title", "")),
                        "heading": str(chunk.metadata.get("heading", "")),
                        "source": str(chunk.metadata.get("source", "")),
                    },
                }
                for position, chunk in enumerate(chunks)
            ]
            index.upsert(vectors=records, namespace=namespace)
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"Could not build the help index: {exc}") from exc
    return {"pages": len(pages), "chunks": len(chunks)}


class HelpSearch:
    """Search the help center Pinecone index (K4, K6, K7, K8)."""

    def __init__(
        self,
        client: Any,
        embeddings: Any,
        index_name: str = "quickbasket-help",
        namespace: str = "quickbasket_help",
        min_score: float = 0.6,
        collection: str | None = None,
    ) -> None:
        self.client = client
        self.embeddings = embeddings
        self.index_name = collection if collection is not None else index_name
        self.namespace = namespace
        self.min_score = float(min_score)

    def search(self, query: str) -> dict[str, Any]:
        """Return the 3 best chunks, best first, or "not found" (K6-K8)."""
        try:
            if not isinstance(query, str) or not query.strip():
                return {"found": False, "results": [], "error": None}
            if hasattr(self.client, "has_index") and not self.client.has_index(
                self.index_name
            ):
                return {"found": False, "results": [], "error": None}
            vector = self.embeddings.embed_query(query)
            index = _index(self.client, self.index_name)
            response = index.query(
                vector=[float(value) for value in vector],
                top_k=3,
                include_metadata=True,
                namespace=self.namespace,
            )
            matches = _field(response, "matches", []) or []
            results: list[dict[str, Any]] = []
            for match in matches:
                meta = _field(match, "metadata", {}) or {}
                results.append(
                    {
                        "text": str(_field(meta, "page_content", "")),
                        "source": str(_field(meta, "source", "")),
                        "file": str(_field(meta, "file", "")),
                        "score": float(_field(match, "score", 0.0) or 0.0),
                    }
                )
            results.sort(key=lambda item: item["score"], reverse=True)
            results = results[:3]
            if not results or results[0]["score"] < self.min_score:
                return {"found": False, "results": [], "error": None}
            return {"found": True, "results": results, "error": None}
        except Exception:  # noqa: BLE001
            return {
                "found": False,
                "results": [],
                "error": HELP_ERROR_MESSAGE,
            }
