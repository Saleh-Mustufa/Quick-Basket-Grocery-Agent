"""Help center knowledge base: pages, chunks, Qdrant index and search (K1-K8)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from langchain_core.documents import Document
from qdrant_client.models import Distance, PointStruct, VectorParams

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


def build_index(
    client: Any,
    embeddings: Any,
    collection: str = "quickbasket_help",
    folder: str = "data/help",
) -> dict[str, int]:
    """Delete and rebuild the help collection with every chunk (K3-K5)."""
    try:
        pages = load_help_pages(folder)
        chunks = split_pages(pages)
        texts = [chunk.page_content for chunk in chunks]
        vectors = embeddings.embed_documents(texts) if texts else []
        dim = len(vectors[0]) if vectors else _embedding_dimension(embeddings, chunks)
        if client.collection_exists(collection):
            client.delete_collection(collection)
        client.create_collection(
            collection_name=collection,
            vectors_config=VectorParams(size=dim, distance=Distance.COSINE),
        )
        if chunks:
            points = [
                PointStruct(
                    id=index + 1,
                    vector=[float(value) for value in vectors[index]],
                    payload={
                        "page_content": chunk.page_content,
                        "metadata": dict(chunk.metadata),
                    },
                )
                for index, chunk in enumerate(chunks)
            ]
            client.upsert(collection_name=collection, points=points, wait=True)
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"Could not build the help index: {exc}") from exc
    return {"pages": len(pages), "chunks": len(chunks)}


class HelpSearch:
    """Search the help center index (K4, K6, K7, K8)."""

    def __init__(
        self,
        client: Any,
        embeddings: Any,
        collection: str = "quickbasket_help",
        min_score: float = 0.6,
    ) -> None:
        self.client = client
        self.embeddings = embeddings
        self.collection = collection
        self.min_score = float(min_score)

    def _vector_store(self) -> Any:
        from langchain_qdrant import QdrantVectorStore

        return QdrantVectorStore(
            client=self.client,
            collection_name=self.collection,
            embedding=self.embeddings,
        )

    def search(self, query: str) -> dict[str, Any]:
        """Return the 3 best chunks, best first, or "not found" (K6-K8)."""
        try:
            if not isinstance(query, str) or not query.strip():
                return {"found": False, "results": [], "error": None}
            if not self.client.collection_exists(self.collection):
                return {"found": False, "results": [], "error": None}
            pairs = self._vector_store().similarity_search_with_score(query, k=3)
            results: list[dict[str, Any]] = []
            for document, score in pairs:
                meta = document.metadata or {}
                results.append(
                    {
                        "text": document.page_content,
                        "source": str(meta.get("source", "")),
                        "file": str(meta.get("file", "")),
                        "score": float(score),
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
