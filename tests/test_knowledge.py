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
from tests.fakes import fake_embeddings, memory_qdrant


def _indexed(collection="test_help", min_score=0.6):
    client = memory_qdrant()
    embeddings = fake_embeddings()
    counts = build_index(client, embeddings, collection=collection)
    return client, embeddings, counts, HelpSearch(
        client, embeddings, collection=collection, min_score=min_score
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
    client = memory_qdrant()
    embeddings = fake_embeddings()
    first = build_index(client, embeddings, collection="idem")
    second = build_index(client, embeddings, collection="idem")
    assert first == {"pages": 20, "chunks": 53}
    assert second == first
    assert client.collection_exists("idem")
    assert client.count("idem").count == 53
    info = client.get_collection("idem")
    assert info.config.params.vectors.size == 64
    # Rebuilding deleted the old collection (no duplicate points beyond 53).
    assert client.count("idem").count == 53


def test_K5_rebuild_index_cli_prints_same_counts_twice():
    client = memory_qdrant()
    embeddings = fake_embeddings()
    first_lines: list[str] = []
    second_lines: list[str] = []
    assert (
        cli.rebuild_index(
            vector_client=client,
            embeddings=embeddings,
            collection="cli_help",
            output_func=first_lines.append,
        )
        == 0
    )
    assert (
        cli.rebuild_index(
            vector_client=client,
            embeddings=embeddings,
            collection="cli_help",
            output_func=second_lines.append,
        )
        == 0
    )
    assert first_lines == second_lines
    assert any("20" in line for line in first_lines)
    assert any("53" in line for line in first_lines)


def test_K6_search_returns_top3_best_first_with_text_source_file_score():
    client, embeddings, _counts, search = _indexed("search_help", min_score=0.6)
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
    client = memory_qdrant()
    embeddings = fake_embeddings()
    build_index(client, embeddings, collection="cutoff")
    chunks = split_pages(load_help_pages("data/help"))
    query = chunks[0].page_content

    low = HelpSearch(client, embeddings, collection="cutoff", min_score=0.6)
    not_found = low.search("Do you have a shop in Lahore?")
    assert not_found == {"found": False, "results": [], "error": None}

    all_scores = HelpSearch(client, embeddings, collection="cutoff", min_score=0.0)
    best_score = all_scores.search(query)["results"][0]["score"]
    at_cutoff = HelpSearch(
        client, embeddings, collection="cutoff", min_score=best_score
    ).search(query)
    assert at_cutoff["found"] is True
    below_cutoff = HelpSearch(
        client, embeddings, collection="cutoff", min_score=best_score + 0.001
    ).search(query)
    assert below_cutoff["found"] is False
    assert below_cutoff["results"] == []


def test_K7_unbuilt_or_empty_index_says_not_found_without_crash():
    client = memory_qdrant()
    embeddings = fake_embeddings()
    search = HelpSearch(client, embeddings, collection="missing", min_score=0.6)
    result = search.search("How much is delivery?")
    assert result == {"found": False, "results": [], "error": None}
    assert search.search("   ")["found"] is False


def test_K8_store_error_returns_clear_error_and_never_crashes():
    class BrokenClient:
        def collection_exists(self, name):
            raise RuntimeError("qdrant is down")

    search = HelpSearch(BrokenClient(), fake_embeddings(), collection="x")
    result = search.search("How much is delivery?")
    assert result["found"] is False
    assert result["results"] == []
    assert isinstance(result["error"], str) and "help center" in result["error"].lower()

    class BrokenBuildClient:
        def collection_exists(self, name):
            raise RuntimeError("qdrant is down")

        def delete_collection(self, name):
            raise RuntimeError("qdrant is down")

        def create_collection(self, **kwargs):
            raise RuntimeError("qdrant is down")

    try:
        build_index(BrokenBuildClient(), fake_embeddings(), collection="x")
    except RuntimeError as exc:
        assert "help index" in str(exc).lower()
    else:  # pragma: no cover
        raise AssertionError("build_index should raise a clear RuntimeError")
    lines: list[str] = []
    code = cli.rebuild_index(
        vector_client=BrokenBuildClient(),
        embeddings=fake_embeddings(),
        collection="x",
        output_func=lines.append,
    )
    assert code == 1
    assert "could not rebuild" in lines[0].lower()
