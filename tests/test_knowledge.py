"""Phase 2 Feature 4 knowledge base tests (K1-K8)."""

from __future__ import annotations

from langchain_core.documents import Document

from copilot import cli
from copilot.knowledge import (
    HelpSearch,
    build_index,
    load_help_pages,
    split_pages,
)
from tests.fakes import fake_embeddings, memory_pinecone


def _indexed(index_name="test_help", namespace="quickbasket_help", min_score=0.6):
    client = memory_pinecone()
    embeddings = fake_embeddings()
    counts = build_index(client, embeddings, index_name=index_name, namespace=namespace)
    return client, embeddings, counts, HelpSearch(
        client, embeddings, index_name=index_name, namespace=namespace, min_score=min_score
    )


def test_K1_load_help_pages_returns_20_pages_with_file_and_title():
    pages = load_help_pages("data/help")
    assert len(pages) == 20
    refund = next(page for page in pages if page.metadata["file"] == "07-refund-policy.md")
    assert refund.metadata["title"] == "Refund policy"
    assert refund.page_content.startswith("# Refund policy")
    assert all(page.metadata.get("file") and page.metadata.get("title") for page in pages)


def test_K2_split_pages_metadata_and_source_format():
    pages = load_help_pages("data/help")
    chunks = split_pages(pages)
    assert len(chunks) == 53
    refund_chunks = [
        chunk
        for chunk in chunks
        if chunk.metadata["file"] == "07-refund-policy.md"
    ]
    assert refund_chunks
    first = refund_chunks[0]
    assert first.metadata["title"] == "Refund policy"
    assert first.metadata["heading"]
    assert first.metadata["source"] == f"Refund policy › {first.metadata['heading']}"
    assert "›" in first.metadata["source"]
    assert len(first.page_content) <= 800


def test_K2_long_section_splits_at_800_with_overlap_and_800_stays_one():
    page = Document(
        page_content="# Long page\n\n## Big section\n" + ("abcdefghij " * 180),
        metadata={"file": "x.md", "title": "Long page"},
    )
    chunks = split_pages([page], max_chars=800, overlap=100)
    assert len(chunks) >= 2
    assert all(len(chunk.page_content) <= 800 for chunk in chunks)
    assert all(chunk.metadata["source"] == "Long page › Big section" for chunk in chunks)
    # The end of one chunk overlaps the start of the next chunk by `overlap` chars.
    assert chunks[0].page_content[-100:] == chunks[1].page_content[:100]

    exact = Document(
        page_content="# Exact\n\n## Section\n" + ("x" * 800),
        metadata={"file": "y.md", "title": "Exact"},
    )
    exact_chunks = split_pages([exact], max_chars=800)
    assert len(exact_chunks) == 1
    assert len(exact_chunks[0].page_content) == 800


def test_K3_K4_K5_build_index_uses_embedding_size_and_is_idempotent():
    client = memory_pinecone()
    embeddings = fake_embeddings()
    first = build_index(client, embeddings, index_name="idem", namespace="idem_ns")
    second = build_index(client, embeddings, index_name="idem", namespace="idem_ns")
    assert first == {"pages": 20, "chunks": 53}
    assert second == first
    assert client.has_index("idem")
    index = client.Index("idem")
    stats = index.describe_index_stats()
    assert stats["namespaces"]["idem_ns"]["vector_count"] == 53
    assert index.dimension == 64
    # Rebuilding deleted the old namespace (no duplicate points beyond 53).
    assert stats["namespaces"]["idem_ns"]["vector_count"] == 53


def test_K5_rebuild_index_cli_prints_same_counts_twice():
    client = memory_pinecone()
    embeddings = fake_embeddings()
    first_lines: list[str] = []
    second_lines: list[str] = []
    assert (
        cli.rebuild_index(
            vector_client=client,
            embeddings=embeddings,
            index_name="cli_help",
            namespace="cli_help",
            output_func=first_lines.append,
        )
        == 0
    )
    assert (
        cli.rebuild_index(
            vector_client=client,
            embeddings=embeddings,
            index_name="cli_help",
            namespace="cli_help",
            output_func=second_lines.append,
        )
        == 0
    )
    assert first_lines == second_lines
    assert any("20" in line for line in first_lines)
    assert any("53" in line for line in first_lines)


def test_K6_search_returns_top3_best_first_with_text_source_file_score():
    client, embeddings, _counts, search = _indexed("search_help", "search_ns", min_score=0.6)
    pages = load_help_pages("data/help")
    chunks = split_pages(pages)
    target = next(
        chunk
        for chunk in chunks
        if chunk.metadata["file"] == "03-delivery-times-and-fees.md"
    )
    result = search.search(target.page_content)
    assert result["found"] is True
    assert result["error"] is None
    assert 1 <= len(result["results"]) <= 3
    top = result["results"][0]
    assert set(top) == {"text", "source", "file", "score"}
    assert top["file"] == "03-delivery-times-and-fees.md"
    assert top["source"] == target.metadata["source"]
    assert top["score"] > 0.95
    scores = [item["score"] for item in result["results"]]
    assert scores == sorted(scores, reverse=True)


def test_K7_below_min_score_not_found_and_at_or_above_found():
    client = memory_pinecone()
    embeddings = fake_embeddings()
    build_index(client, embeddings, index_name="cutoff", namespace="cutoff")
    chunks = split_pages(load_help_pages("data/help"))
    query = chunks[0].page_content

    low = HelpSearch(client, embeddings, index_name="cutoff", namespace="cutoff", min_score=0.6)
    not_found = low.search("Do you have a shop in Lahore?")
    assert not_found == {"found": False, "results": [], "error": None}

    all_scores = HelpSearch(
        client, embeddings, index_name="cutoff", namespace="cutoff", min_score=0.0
    )
    best_score = all_scores.search(query)["results"][0]["score"]
    at_cutoff = HelpSearch(
        client,
        embeddings,
        index_name="cutoff",
        namespace="cutoff",
        min_score=best_score,
    ).search(query)
    assert at_cutoff["found"] is True
    below_cutoff = HelpSearch(
        client,
        embeddings,
        index_name="cutoff",
        namespace="cutoff",
        min_score=best_score + 0.001,
    ).search(query)
    assert below_cutoff["found"] is False
    assert below_cutoff["results"] == []


def test_K7_unbuilt_or_empty_index_says_not_found_without_crash():
    client = memory_pinecone()
    embeddings = fake_embeddings()
    search = HelpSearch(client, embeddings, index_name="missing", namespace="help", min_score=0.6)
    result = search.search("How much is delivery?")
    assert result == {"found": False, "results": [], "error": None}
    assert search.search("   ")["found"] is False


def test_K8_store_error_returns_clear_error_and_never_crashes():
    class BrokenClient:
        def query(self, **kwargs):
            raise RuntimeError("pinecone is down")

    search = HelpSearch(BrokenClient(), fake_embeddings(), index_name="x", namespace="x")
    result = search.search("How much is delivery?")
    assert result["found"] is False
    assert result["results"] == []
    assert isinstance(result["error"], str) and "help center" in result["error"].lower()

    class BrokenBuildClient:
        def delete(self, **kwargs):
            raise RuntimeError("pinecone is down")

        def upsert(self, **kwargs):
            raise RuntimeError("pinecone is down")

    try:
        build_index(BrokenBuildClient(), fake_embeddings(), index_name="x", namespace="x")
    except RuntimeError as exc:
        assert "help index" in str(exc).lower()
    else:  # pragma: no cover
        raise AssertionError("build_index should raise a clear RuntimeError")
    lines: list[str] = []
    code = cli.rebuild_index(
        vector_client=BrokenBuildClient(),
        embeddings=fake_embeddings(),
        index_name="x",
        namespace="x",
        output_func=lines.append,
    )
    assert code == 1
    assert "could not rebuild" in lines[0].lower()
