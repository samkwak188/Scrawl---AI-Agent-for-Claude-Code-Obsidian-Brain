from nemoclaw.analysis import (
    _analysis_content_limit,
    _analysis_input_text,
    _best_effort_summary_excerpt,
)
from nemoclaw.models import RawContent


def test_analysis_input_prioritizes_native_phase3_blocks() -> None:
    raw = RawContent(
        source_url="https://www.instagram.com/reel/example/",
        source_type="instagram_dm_native",
        text=(
            "--- REEL CAPTION ---\n"
            "Comment AI and I will DM you the repo.\n\n"
            "--- EXTERNAL SURFACE (com.instagram.android / BrowserLite) ---\n"
            "URL: https://github.com/example/repo\n\n"
            "--- NATIVE LINKED GITHUB: example/repo ---\n"
            "# example/repo\n"
            "README body goes here.\n"
        ),
    )

    prioritized = _analysis_input_text(raw)

    assert prioritized.startswith("--- NATIVE LINKED GITHUB: example/repo ---")
    assert "--- REEL CAPTION ---" in prioritized


def test_native_phase3_excerpt_prefers_linked_content_and_uses_higher_limit() -> None:
    raw = RawContent(
        source_url="https://www.instagram.com/reel/example/",
        source_type="instagram_dm_native",
        text=(
            "--- REEL CAPTION ---\n"
            "Comment AI and I will DM you the repo.\n\n"
            "--- NATIVE LINKED GITHUB: example/repo ---\n"
            "# example/repo\n"
            "Rich technical README details.\n"
        ),
    )

    assert _analysis_content_limit(raw) == 250000
    assert _best_effort_summary_excerpt(raw).startswith("# example/repo")
