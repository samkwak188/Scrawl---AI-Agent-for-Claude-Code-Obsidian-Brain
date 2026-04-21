"""Unit tests for extraction helpers (no browser)."""

from nemoclaw.utils import (
    is_google_docs_document_url,
    is_notion_public_page_url,
    normalize_google_docs_url,
)
from nemoclaw.agents.extraction import (
    _google_document_id,
    _looks_like_html_login_or_error,
    _merge_dom_frame_texts,
)


def test_normalize_google_docs_url():
    u = (
        "https://docs.google.com/document/d/abcXYZ_09/mobilebasic"
        "?fbclid=IwAR0test&utm_source=ig"
    )
    assert is_google_docs_document_url(u)
    n = normalize_google_docs_url(u)
    assert n == "https://docs.google.com/document/d/abcXYZ_09/edit"
    assert "fbclid" not in n


def test_google_document_id():
    assert _google_document_id("https://docs.google.com/document/d/abcXYZ_09/edit") == "abcXYZ_09"
    assert _google_document_id("https://example.com/doc") is None


def test_looks_like_html():
    assert _looks_like_html_login_or_error(b"<!DOCTYPE html><html>")
    assert _looks_like_html_login_or_error(b"")
    assert not _looks_like_html_login_or_error(b"Chapter 1\n\nHello world.\n")


def test_is_notion_public_page_url():
    assert is_notion_public_page_url("https://yaroai.notion.site/AI-Infrastructure-Stack-abc")
    assert is_notion_public_page_url("https://www.notion.so/My-Page-123")
    assert is_notion_public_page_url("https://notion.so/x")
    assert not is_notion_public_page_url("https://example.com/notion.site/foo")
    assert not is_notion_public_page_url("")


def test_merge_dom_frame_texts():
    long = ("alpha " * 50).strip()
    short = "alpha "
    assert _merge_dom_frame_texts([long, short]) == long
    a = ("first unique paragraph " * 5).strip()
    b = ("second block " * 5).strip()
    m = _merge_dom_frame_texts([a, b])
    assert a in m and b in m
