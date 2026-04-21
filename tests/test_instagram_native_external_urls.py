"""Unit tests for external URL normalization used by instagram_native fallbacks."""

from nemoclaw.agents.instagram_native import (
    _collect_thread_external_url_candidates,
    _extract_bare_external_urls_from_texts,
    _first_external_url_from_candidates,
    _normalize_external_http_url,
)


def test_normalize_skips_instagram_hosts() -> None:
    assert _normalize_external_http_url("https://www.instagram.com/foo") is None
    assert _normalize_external_http_url("https://l.instagram.com/l.php") is None


def test_normalize_accepts_external_https() -> None:
    assert _normalize_external_http_url("https://example.com/path") == "https://example.com/path"


def test_normalize_prepends_scheme_for_bare_domain() -> None:
    assert _normalize_external_http_url("example.org/guide") == "https://example.org/guide"


def test_bare_domain_extraction() -> None:
    text = "Check higgsfield.ai/start for the tool"
    found = _extract_bare_external_urls_from_texts([text])
    assert any("higgsfield.ai" in u for u in found)


def test_collect_thread_candidates_from_recent_lines() -> None:
    payload = {
        "links": [],
        "recent_lines": [
            "Message: visit https://docs.example.com/x",
            "CTA Button: Get guide",
        ],
    }
    c = _collect_thread_external_url_candidates(payload)
    assert "https://docs.example.com/x" in c


def test_first_external_prefers_first_valid() -> None:
    u = _first_external_url_from_candidates(
        ["https://instagram.com/x", "https://partner.site/go"]
    )
    assert u == "https://partner.site/go"
