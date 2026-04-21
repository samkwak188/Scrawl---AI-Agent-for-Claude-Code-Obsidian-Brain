"""Unit tests for website research helpers (no browser, no LLM)."""

from nemoclaw.agents.website import _is_pdf_link, _merge_website_text_blocks


def test_is_pdf_link():
    assert _is_pdf_link("https://example.com/guide.pdf")
    assert _is_pdf_link("https://example.com/a/b/file.PDF?x=1")
    assert not _is_pdf_link("https://example.com/page")
    assert not _is_pdf_link("")


def test_merge_website_text_blocks_truncates():
    a = "alpha " * 100
    b = "beta " * 100
    m = _merge_website_text_blocks(a, b, max_chars=200)
    assert "alpha" in m or "beta" in m
    assert "TRUNCATED" in m or len(m) <= 400


def test_merge_website_text_blocks_one_side():
    assert "only" in _merge_website_text_blocks("only select", None, max_chars=5000)
    assert "agent" in _merge_website_text_blocks(None, "agent side", max_chars=5000)
