"""
Instagram native-app automation pipeline.

This module adds a second Instagram pipeline that keeps the existing Playwright
workflow intact while introducing Android Emulator + Appium support for
native-only DM surfaces.
"""

from __future__ import annotations

import asyncio
import importlib.util
import logging
import os
import re
import subprocess
import tempfile
import time
import threading
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from shutil import which
from typing import Any
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from nemoclaw.llm import InferenceRouter
from nemoclaw.models import RawContent
from nemoclaw.utils import prioritize_native_followup_links

logger = logging.getLogger("nemoclaw.instagram_native")


# Prefer multi-word phrases — short single words match composer / chrome on strict ADB paths.
DEFAULT_QUICK_REPLIES = [
    "Send link",
    "Get link",
    "Get it",
    "Tap here",
    "Click here",
    "Download",
    "Yes please",
    "Free guide",
    "Start",
    "Tutorial",
    "Get access",
    "Claim now",
    "Grab it",
    "Send it to me",
    "Get the guide",
]

DEFAULT_COMMENT_BUTTONS = [
    "Comment",
    "Comments",
    "Add a comment",
    "View comments",
    "View all comments",
    "Reply",
]

COMMENT_ENTRY_RESOURCE_TERMS = [
    "comment",
    "reply",
    "composer",
]

COMMENT_SHEET_HINTS = [
    "Most relevant",
    "Newest first",
    "All comments",
    "Add a comment",
    "Write a comment",
    "Replying to",
]

DEFAULT_SEND_BUTTONS = [
    "Post",
    "Send",
    "Reply",
]

DEFAULT_INBOX_HINTS = [
    "Messages",
    "Direct",
    "Messenger",
    "Inbox",
]

DEFAULT_DIALOG_BUTTONS = [
    "Not now",
    "Not Now",
    "Later",
    "Maybe later",
    "Skip",
    "Cancel",
    "Close",
    "OK",
    "Allow",
]

THREAD_SURFACE_HINTS = [
    "Type a message",
    "Camera",
    "Call",
    "Video chat",
    "sent an attachment",
]

BROWSER_PACKAGES = [
    "com.android.chrome",
    "org.mozilla.firefox",
    "com.microsoft.emmx",
    "com.sec.android.app.sbrowser",
    "com.opera.browser",
    "com.brave.browser",
]

BROWSER_URL_RESOURCE_IDS = [
    "com.android.chrome:id/url_bar",
    "com.google.android.apps.chrome:id/url_bar",
    "com.microsoft.emmx:id/url_bar",
    "org.mozilla.firefox:id/mozac_browser_toolbar_url_view",
]

REEL_PROFILE_IDS = [
    "com.instagram.android:id/clips_author_username",
    "com.instagram.android:id/clips_author_profile_pic",
]

REEL_COMMENT_ENTRY_IDS = [
    "com.instagram.android:id/comment_button",
    "com.instagram.android:id/comment_composer_text_view",
    "com.instagram.android:id/comment_count",
]

COMMENT_SHEET_IDS = [
    "com.instagram.android:id/comment_composer_parent_updated",
    "com.instagram.android:id/layout_comment_thread_edittext_multiline",
]

COMMENT_EDITTEXT_IDS = [
    "com.instagram.android:id/layout_comment_thread_edittext_multiline",
]

COMMENT_POST_IDS = [
    "com.instagram.android:id/layout_comment_thread_post_button_icon",
]

PROFILE_SURFACE_IDS = [
    "com.instagram.android:id/profile_header_container",
    "com.instagram.android:id/profile_action_bar",
    "com.instagram.android:id/profile_header_follow_button",
]

PROFILE_FOLLOW_IDS = [
    "com.instagram.android:id/profile_header_user_action_follow_button",
    "com.instagram.android:id/profile_header_follow_button",
]

PROFILE_RELATIONSHIP_SHEET_IDS = [
    "com.instagram.android:id/background_dimmer",
    "com.instagram.android:id/layout_container_bottom_sheet",
    "com.instagram.android:id/follow_sheet_unfollow_row",
]

THREAD_SURFACE_IDS = [
    "com.instagram.android:id/thread_fragment_container",
    "com.instagram.android:id/direct_thread_header",
    "com.instagram.android:id/message_list",
]

THREAD_HEADER_TITLE_IDS = [
    "com.instagram.android:id/header_title",
]

THREAD_HEADER_SUBTITLE_IDS = [
    "com.instagram.android:id/header_subtitle",
]

THREAD_MESSAGE_TEXT_IDS = [
    "com.instagram.android:id/message_text",
]

THREAD_ACTION_LOG_IDS = [
    "com.instagram.android:id/message_action_log",
]

THREAD_CARD_TEXT_IDS = [
    "com.instagram.android:id/caption_title",
]

THREAD_CTA_IDS = [
    "com.instagram.android:id/cta_button",
]

# Story/profile chrome can masquerade as buttons; never prefer these over real DM CTAs.
THREAD_CTA_NAV_SKIP_SUBSTRINGS = (
    "open story",
    "view story",
    "watch story",
    "view profile",
    "see post",
    "view reel",
    "watch reel",
)

THREAD_COMPOSER_IDS = [
    "com.instagram.android:id/row_thread_composer_edittext",
]

THREAD_CONTEXT_PROFILE_IDS = [
    "com.instagram.android:id/view_profile_button",
]

MESSAGE_REQUEST_TITLE_IDS = [
    "com.instagram.android:id/thread_disabled_title",
]

MESSAGE_REQUEST_ACCEPT_IDS = [
    "com.instagram.android:id/permissions_choice_button_right",
]

EXTERNAL_CONFIRM_TITLE_IDS = [
    "com.instagram.android:id/external_link_title",
]

EXTERNAL_CONFIRM_PRIMARY_IDS = [
    "com.instagram.android:id/bb_primary_action_container",
    "com.instagram.android:id/bottom_button",
]

EXTERNAL_CONFIRM_CLOSE_IDS = [
    "com.instagram.android:id/cross_bar_icon",
]

IN_APP_BROWSER_SURFACE_IDS = [
    "com.instagram.android:id/browser_lite_root_container",
    "com.instagram.android:id/browser_container",
    "com.instagram.android:id/webview_frame_container",
]

IN_APP_BROWSER_DOMAIN_IDS = [
    "com.instagram.android:id/ig_browser_text_subtitle",
]

IN_APP_BROWSER_MENU_BUTTON_IDS = [
    "com.instagram.android:id/ig_browser_menu_button",
]

IN_APP_BROWSER_MENU_ITEM_IDS = [
    "com.instagram.android:id/title_textview",
    "android:id/text1",
    "android:id/title",
    "com.android.chrome:id/title",
]

IN_APP_BROWSER_CLOSE_IDS = [
    "com.instagram.android:id/ig_browser_close_button",
]

IN_APP_BROWSER_MENU_HINTS = [
    "Copy link",
    "Open in Chrome",
    "Browser settings",
    "Share via",
]

QUICK_REPLY_SKIP_SUBSTRINGS = (
    "link history",
    "double tap for a list of links",
    "copy link",
    "open in chrome",
    "browser settings",
    "privacy policy",
    "report website",
    "refresh",
    "share via",
    "share via direct",
)

NATIVE_DM_DECISION_PROMPT = """\
You are deciding the NEXT SINGLE ACTION for a constrained Instagram native-DM automation.

Goal:
- keep progressing INSIDE THE DM until one of these is true:
  1. a real external link is available for browser handoff
  2. the DM itself already contains the final substantive information

Rules:
- Work from the newest visible DM turn, not from older buttons still visible higher in the thread.
- If a newer message turn presents a CTA, treat that as the active progression control.
- Never stop early just because the same button label appears again on a later DM turn.
- If the newest creator instruction is clearly asking for a button press and a CTA is visible for that turn, choose `tap_cta`.
- Only choose `finish_with_thread_content` if the final information is already present in the DM and no further CTA/button press is needed.
- Only choose `wait` if no correct tap is currently available and the bot likely needs a moment to respond.
- Do not invent buttons that are not in the candidate lists.
- Prefer the exact visible CTA/quick-reply labels passed in the candidate lists.

Return ONLY JSON:
{
  "action": "tap_cta" | "tap_quick_reply" | "wait" | "finish_with_thread_content",
  "label": "<exact button label when tapping, else empty string>",
  "reason": "<brief reason>"
}
"""

GENERIC_THREAD_CTA_TOKENS = (
    "send",
    "link",
    "click",
    "tap",
    "try",
    "get",
    "guide",
    "open",
    "download",
    "claim",
    "access",
    "join",
    "watch",
    "read",
    "view",
)

GENERIC_THREAD_CTA_EXACT_SKIP = {
    "accept",
    "block",
    "camera",
    "call",
    "close",
    "delete",
    "following",
    "message",
    "messages",
    "requested",
    "search",
    "video chat",
    "view profile",
}

GENERIC_THREAD_CTA_SUBSTRING_SKIP = (
    "accept message request",
    "message requests",
    "new message",
    "tap and hold to react",
)

FOLLOW_GATE_THREAD_HINTS = (
    "right after you follow me",
    "once you follow me",
    "when you follow me",
    "especially for my followers",
    "for my followers",
    "follow me, i",
    "after you follow me",
)

GENERIC_THREAD_TEXT_EXACT_SKIP = {
    "accept",
    "block",
    "camera",
    "call",
    "delete",
    "message",
    "messages",
    "search",
    "video chat",
    "view profile",
}

GENERIC_THREAD_TEXT_SUBSTRING_SKIP = (
    "accept message request",
    "message requests",
    "new message",
    "tap and hold to react",
)


def _native_config(config: dict[str, Any]) -> dict[str, Any]:
    return config.get("instagram_native", {})


def _expand_path(value: str | None) -> str | None:
    if not value:
        return None
    return str(Path(value).expanduser())


def _extract_handle_from_url(url: str) -> str:
    match = re.search(r"instagram\.com/([^/?#]+)", url)
    if match and match.group(1) not in ("reel", "reels", "p", "stories", "explore"):
        return match.group(1)
    return ""


def _extract_handle_from_caption_text(text: str) -> str:
    body = (text or "").strip()
    if not body:
        return ""
    patterns = [
        r"likes,\s+\d[\d,]*\s+comments\s+-\s*([A-Za-z0-9._]+)\s+on\s+",
        r"-\s*([A-Za-z0-9._]+)\s+on\s+[A-Z][a-z]+\s+\d{1,2},\s+\d{4}",
        r"@([A-Za-z0-9._]+)",
    ]
    for pattern in patterns:
        match = re.search(pattern, body, flags=re.IGNORECASE)
        if match:
            handle = (match.group(1) or "").strip().lstrip("@")
            if handle and handle.lower() not in {"instagram", "reel", "reels"}:
                return handle
    return ""


def _sanitize_comment_keyword(value: str | None, fallback: str = "GUIDE") -> str:
    """Preserve casing for explicit keywords; uppercase only when falling back to default."""
    cleaned = re.sub(r"[^A-Za-z0-9_\-\s]", " ", str(value or ""))
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if cleaned:
        return cleaned
    fallback_cleaned = re.sub(r"[^A-Za-z0-9_\-\s]", " ", str(fallback or "GUIDE"))
    fallback_cleaned = re.sub(r"\s+", " ", fallback_cleaned).strip() or "GUIDE"
    return fallback_cleaned.upper()


def _is_likely_dm_quick_reply(label: str) -> bool:
    """
    True only for short, chip-like quick replies — not thread headers, story rows,
    or fragments of bot message body.
    """
    raw = (label or "").strip()
    if not raw:
        return False
    low = raw.lower()
    if len(low) < 3 or len(raw) > 40:
        return False
    if "\n" in raw or "," in raw:
        return False
    if any(skip in low for skip in THREAD_CTA_NAV_SKIP_SUBSTRINGS):
        return False
    if low in {
        "back",
        "close",
        "cancel",
        "done",
        "ok",
        "edit",
        "delete",
        "reply",
        "forward",
        "copy",
        "remove",
        "report",
        "mute",
        "block",
        "info",
        "details",
    }:
        return False
    if "http" in low:
        return False
    if len(raw.split()) > 5:
        return False
    if re.search(r"\d+\s*[mhd]\b", low):
        return False
    for sym in ("·", "❤", "⬆", "👇", "🔥", "…"):
        if sym in raw:
            return False
    # Thread header / composer chrome, not bot quick-reply chips
    if any(
        x in low
        for x in (
            "audio call",
            "video call",
            "voice call",
            "persistent menu",
            "camera roll",
            "new message",
            "search messages",
        )
    ):
        return False
    # Single-token Instagram handles / usernames (not real quick-reply chips)
    allowed_one_word = frozenset(
        {"yes", "no", "ok", "sure", "start", "here", "link", "send", "guide", "free"}
    )
    if " " not in raw and re.match(r"^[a-z0-9._]+$", low):
        if low not in allowed_one_word and 4 <= len(low) <= 32:
            return False
    return True


def _http_ok(url: str, timeout: float = 1.5) -> bool:
    try:
        req = Request(url, headers={"User-Agent": "SigNal/1.0"})
        with urlopen(req, timeout=timeout) as resp:
            return 200 <= resp.status < 500
    except Exception:
        return False


def _run_command(args: list[str], timeout: float = 20.0) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()
    except subprocess.TimeoutExpired:
        return 124, "", f"timeout after {timeout:.1f}s"


def _resolve_android_sdk_root(config: dict[str, Any]) -> str | None:
    native = _native_config(config)
    configured = _expand_path(native.get("android_sdk_root"))
    if configured and Path(configured).exists():
        return configured

    for env_name in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        env_value = os.environ.get(env_name)
        if env_value and Path(env_value).expanduser().exists():
            return str(Path(env_value).expanduser())

    default_root = Path("~/Library/Android/sdk").expanduser()
    if default_root.exists():
        return str(default_root)

    # Homebrew's android-commandlinetools formula installs the SDK layout here on Apple Silicon.
    brew_roots = [
        Path("/opt/homebrew/share/android-commandlinetools"),
        Path("/usr/local/share/android-commandlinetools"),
    ]
    for brew_root in brew_roots:
        if brew_root.exists():
            return str(brew_root)
    return None


def _resolve_adb_path(config: dict[str, Any]) -> str | None:
    native = _native_config(config)
    configured = _expand_path(native.get("adb_path"))
    if configured and Path(configured).exists():
        return configured

    sdk_root = _resolve_android_sdk_root(config)
    if sdk_root:
        candidate = Path(sdk_root) / "platform-tools" / "adb"
        if candidate.exists():
            return str(candidate)

    found = which("adb")
    return found


def _resolve_emulator_path(config: dict[str, Any]) -> str | None:
    native = _native_config(config)
    configured = _expand_path(native.get("emulator_path"))
    if configured and Path(configured).exists():
        return configured

    sdk_root = _resolve_android_sdk_root(config)
    if sdk_root:
        candidate = Path(sdk_root) / "emulator" / "emulator"
        if candidate.exists():
            return str(candidate)

    found = which("emulator")
    return found


def _resolve_appium_path(config: dict[str, Any]) -> str | None:
    native = _native_config(config)
    configured = _expand_path(native.get("appium_path"))
    if configured and Path(configured).exists():
        return configured
    return which("appium")


def _detect_first_device(adb_path: str | None) -> str | None:
    if not adb_path:
        return None
    try:
        _, stdout, _ = _run_command([adb_path, "devices"], timeout=10.0)
    except Exception:
        return None

    devices: list[str] = []
    for line in stdout.splitlines():
        line = line.strip()
        if not line or line.startswith("List of devices attached"):
            continue
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device":
            devices.append(parts[0])

    for device in devices:
        if device.startswith("emulator-"):
            return device
    return devices[0] if devices else None


def _package_installed(adb_path: str | None, serial: str | None, package_name: str) -> bool | None:
    if not adb_path or not serial:
        return None
    try:
        _, stdout, _ = _run_command(
            [adb_path, "-s", serial, "shell", "pm", "list", "packages", package_name],
            timeout=15.0,
        )
        return package_name in stdout
    except Exception:
        return None


def _android_boot_completed(adb_path: str | None, serial: str | None) -> bool:
    if not adb_path or not serial:
        return False
    try:
        _, stdout, _ = _run_command(
            [adb_path, "-s", serial, "shell", "getprop", "sys.boot_completed"],
            timeout=10.0,
        )
        return stdout.strip() == "1"
    except Exception:
        return False


def _python_module_present(module_name: str) -> bool:
    return importlib.util.find_spec(module_name) is not None


def _extract_text_blobs(xml_text: str) -> list[str]:
    values: list[str] = []
    seen: set[str] = set()

    def _add(value: str | None) -> None:
        if not value:
            return
        cleaned = re.sub(r"\s+", " ", value).strip()
        if len(cleaned) < 2 or cleaned in seen:
            return
        seen.add(cleaned)
        values.append(cleaned)

    try:
        root = ET.fromstring(xml_text)
        for node in root.iter():
            _add(node.attrib.get("text"))
            _add(node.attrib.get("content-desc"))
            _add(node.attrib.get("resource-id"))
    except Exception:
        for match in re.findall(r'(?:text|content-desc|resource-id)="([^"]+)"', xml_text):
            _add(match)

    return values


def _extract_ui_nodes(xml_text: str) -> list[dict[str, str]]:
    nodes: list[dict[str, str]] = []
    try:
        root = ET.fromstring(xml_text)
        for node in root.iter():
            nodes.append(
                {
                    "resource_id": (node.attrib.get("resource-id") or "").strip(),
                    "text": (node.attrib.get("text") or "").strip(),
                    "content_desc": (node.attrib.get("content-desc") or "").strip(),
                    "bounds": (node.attrib.get("bounds") or "").strip(),
                    "clickable": (node.attrib.get("clickable") or "").strip(),
                    "class": (node.attrib.get("class") or node.tag or "").strip(),
                }
            )
    except Exception:
        pass
    return nodes


def _bounds_top(bounds: str) -> int:
    nums = [int(x) for x in re.findall(r"\d+", bounds or "")]
    return nums[1] if len(nums) >= 2 else 0


def _bounds_bottom(bounds: str) -> int:
    nums = [int(x) for x in re.findall(r"\d+", bounds or "")]
    if len(nums) >= 4:
        return nums[3]
    return nums[1] if len(nums) >= 2 else 0


def _bounds_center(bounds: str) -> tuple[int, int] | None:
    nums = [int(x) for x in re.findall(r"\d+", bounds or "")]
    if len(nums) < 4:
        return None
    x1, y1, x2, y2 = nums[:4]
    return int((x1 + x2) / 2), int((y1 + y2) / 2)


def _dm_latest_content_anchor_top(nodes: list[dict[str, str]]) -> int | None:
    """
    Largest top-Y among visible DM message/card text rows. Newer bubbles sit lower
    on screen, so their first text line has the greatest top coordinate.
    """
    tops: list[int] = []
    for node in nodes:
        rid = (node.get("resource_id") or "")
        if rid not in THREAD_MESSAGE_TEXT_IDS and rid not in THREAD_CARD_TEXT_IDS:
            continue
        blob = (node.get("text") or "").strip() or (node.get("content_desc") or "").strip()
        if not blob:
            continue
        tops.append(_bounds_top(node.get("bounds") or ""))
    return max(tops) if tops else None


def _filter_y_latest_turn_only(
    scored: list[tuple[int, Any]],
    nodes: list[dict[str, str]],
    *,
    slop_px: int,
) -> list[tuple[int, Any]]:
    """
    Keep interactive nodes (quick replies, CTAs) aligned with the latest message
    turn only. First tuple field is element top-Y (screen coords).

    Without a text/card anchor, keep only the bottommost cluster of candidates
    (avoids tapping stale chips from older turns when hierarchy hides anchors).
    """
    if not scored:
        return []
    anchor = _dm_latest_content_anchor_top(nodes)
    if anchor is not None:
        cutoff = anchor - max(0, int(slop_px))
        return [row for row in scored if row[0] >= cutoff]
    max_y = max(row[0] for row in scored)
    tie_slop = 24
    return [row for row in scored if row[0] >= max_y - tie_slop]


def _extract_links_from_texts(texts: list[str]) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    pattern = re.compile(r"https?://[^\s<>\"]+")

    for text in texts:
        for match in pattern.findall(text):
            if match not in seen:
                seen.add(match)
                found.append(match.rstrip(".,)"))
    return found


def _looks_like_url(value: str) -> bool:
    cleaned = (value or "").strip()
    return cleaned.startswith("http://") or cleaned.startswith("https://")


def _external_http_url_has_routing(url: str) -> bool:
    """
    True when the URL is more than a bare marketing host (e.g. chrome subtitle ``airtable.com``).

    Full shared links almost always have a non-empty path and/or query string.
    """
    try:
        p = urlparse((url or "").strip())
        if not (p.scheme or "").lower().startswith("http"):
            return False
        if p.query or (p.fragment and p.fragment.strip()):
            return True
        parts = [seg for seg in (p.path or "").split("/") if seg]
        return len(parts) >= 1
    except Exception:
        return False


_INTERNAL_LINK_HOST_SUFFIXES = (
    "instagram.com",
    "facebook.com",
    "fb.com",
    "fb.me",
    "messenger.com",
    "meta.com",
    "threads.net",
    "cdninstagram.com",
)


def _url_host_is_internal(host: str) -> bool:
    h = (host or "").lower().strip(".")
    if not h:
        return True
    return any(h == suffix or h.endswith("." + suffix) for suffix in _INTERNAL_LINK_HOST_SUFFIXES)


def _normalize_external_http_url(candidate: str) -> str | None:
    """Return a usable https URL for an off-Instagram destination, or None."""
    c = (candidate or "").strip().rstrip(".,);\"'")
    if not c:
        return None
    if not re.match(r"^https?://", c, re.I):
        if re.match(r"^[a-zA-Z0-9]", c):
            c = "https://" + c
    if not _looks_like_url(c):
        return None
    try:
        host = (urlparse(c).hostname or "").strip()
    except Exception:
        return None
    if _url_host_is_internal(host):
        return None
    return c


def _first_external_url_from_candidates(candidates: list[str]) -> str | None:
    for raw in candidates:
        norm = _normalize_external_http_url(raw)
        if norm:
            return norm
    return None


# DM copy often includes bare domains without a scheme (e.g. creator.com/path).
_BARE_URL_RE = re.compile(
    r"\b((?:[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+"
    r"(?:com|net|org|io|co|ai|app|dev|gg|me|page|site|store|shop|link|xyz|tv|fm|us|uk)"
    r"(?:/[^\s<>\"'´`)\],]+)?)\b",
    re.IGNORECASE,
)


def _extract_bare_external_urls_from_texts(texts: list[str]) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for text in texts or []:
        for match in _BARE_URL_RE.findall(text or ""):
            norm = _normalize_external_http_url(match)
            if norm and norm not in seen:
                seen.add(norm)
                found.append(norm)
    return found


def _collect_thread_external_url_candidates(payload: dict[str, Any]) -> list[str]:
    """
    Return external-URL candidates from the DM thread payload, newest-first.

    Ordering matters because _first_external_url_from_candidates takes the
    first valid result.  We want the URL from the bot's LATEST reply, not a
    stale URL from an earlier message.

    Sources (in priority order):
      1. latest_message_links  — links extracted by harvest_direct_thread from
         only the bottom 3 (newest) messages.  Most likely to be the final URL.
      2. recent_lines text scan — all 10 recent lines parsed for http(s) URLs and
         bare domains, ordered bottom-up so newest lines win.
         This covers links that weren't in a THREAD_MESSAGE_TEXT_IDS node.

    Explicitly NOT included: payload["links"]
      harvest_direct_thread accumulates links from every visible node on screen,
      including old messages at the top of the thread (original reel URL, profile
      URL, etc.).  Including it here causes the wrong/random URL to be selected.
    """
    lines = payload.get("recent_lines") or []
    blobs: list[str] = []
    # Iterate in reverse so bottom (newest) message text appears first in blobs,
    # giving those URLs higher priority when the list is deduplicated below.
    for line in reversed(lines):
        s = (line or "").strip()
        if not s:
            continue
        if ":" in s:
            prefix, rest = s.split(":", 1)
            if prefix.strip().lower() in {"message", "action", "card", "cta button"}:
                blobs.append(rest.strip())
            else:
                blobs.append(s)
        else:
            blobs.append(s)
    merged: list[str] = []
    # Priority 1: links harvested from the newest messages specifically.
    merged.extend(payload.get("latest_message_links") or [])
    # Priority 2: full URLs parsed from all recent lines (newest first via reversed).
    merged.extend(_extract_links_from_texts(blobs))
    # Priority 3: bare domain patterns (e.g. "notion.so/...") in the same order.
    merged.extend(_extract_bare_external_urls_from_texts(blobs))
    return _dedupe_keep_order(merged)


def _clean_native_label(value: str | None) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _lower_native_label(value: str | None) -> str:
    return _clean_native_label(value).lower()


def _is_generic_thread_cta_label(value: str | None) -> bool:
    low = _lower_native_label(value)
    if not low or len(low) < 2:
        return False
    if low in GENERIC_THREAD_CTA_EXACT_SKIP:
        return False
    if any(token in low for token in GENERIC_THREAD_CTA_SUBSTRING_SKIP):
        return False
    return any(token in low for token in GENERIC_THREAD_CTA_TOKENS)


def _is_generic_thread_text_label(value: str | None) -> bool:
    low = _lower_native_label(value)
    if not low or len(low) < 2:
        return False
    if _looks_like_url(low):
        return True
    if low in GENERIC_THREAD_TEXT_EXACT_SKIP:
        return False
    if any(token in low for token in GENERIC_THREAD_TEXT_SUBSTRING_SKIP):
        return False
    return True


def _thread_payload_blob(payload: dict[str, Any] | None) -> str:
    if not payload:
        return ""
    parts = [
        *(payload.get("recent_lines") or []),
        *(payload.get("cta_labels") or []),
        str(payload.get("header_title") or ""),
        str(payload.get("header_subtitle") or ""),
    ]
    return "\n".join(part for part in parts if part).lower()


def _thread_payload_action_marker(payload: dict[str, Any] | None, label: str | None = None) -> tuple[str, str]:
    return (_thread_payload_blob(payload), _lower_native_label(label))


def _match_decision_label(choice: str | None, candidates: list[str]) -> str:
    wanted = _clean_native_label(choice)
    if not wanted:
        return ""
    wanted_low = wanted.lower()
    cleaned = [_clean_native_label(candidate) for candidate in candidates if _clean_native_label(candidate)]
    for candidate in cleaned:
        if candidate.lower() == wanted_low:
            return candidate
    for candidate in cleaned:
        low = candidate.lower()
        if wanted_low in low or low in wanted_low:
            return candidate
    return ""


def _native_labels_equivalent(left: str | None, right: str | None) -> bool:
    left_clean = _clean_native_label(left)
    right_clean = _clean_native_label(right)
    if not left_clean or not right_clean:
        return False
    left_low = left_clean.lower()
    right_low = right_clean.lower()
    return left_low == right_low or left_low in right_low or right_low in left_low


def _active_cta_labels_from_payload(payload: dict[str, Any] | None) -> list[str]:
    if not payload:
        return []
    recent_lines = payload.get("recent_lines") or []
    latest: list[str] = []
    seen: set[str] = set()
    collecting = False
    for line in reversed(recent_lines):
        cleaned = _clean_native_label(line)
        is_cta_line = cleaned.lower().startswith("cta button:")
        if not collecting and not is_cta_line:
            continue
        if collecting and not is_cta_line:
            break
        if is_cta_line:
            collecting = True
            label = _clean_native_label(cleaned.split(":", 1)[1] if ":" in cleaned else cleaned)
            low = label.lower()
            if label and low not in seen:
                seen.add(low)
                latest.append(label)

    if latest:
        return latest

    fallback: list[str] = []
    for label in reversed(payload.get("cta_labels") or []):
        cleaned = _clean_native_label(label)
        low = cleaned.lower()
        if cleaned and low not in seen:
            seen.add(low)
            fallback.append(cleaned)
    return fallback


def _active_dm_window(payload: dict[str, Any] | None, *, max_lines: int = 4) -> list[str]:
    if not payload:
        return []
    recent_lines = [_clean_native_label(line) for line in (payload.get("recent_lines") or []) if _clean_native_label(line)]
    if not recent_lines:
        return []

    last_cta_index = -1
    for index, line in enumerate(recent_lines):
        if line.lower().startswith("cta button:"):
            last_cta_index = index

    if last_cta_index == -1:
        return recent_lines[-max_lines:]

    start = max(0, last_cta_index - (max_lines - 1))
    return recent_lines[start:last_cta_index + 1]


def _thread_payload_requires_follow(payload: dict[str, Any] | None) -> bool:
    blob = _thread_payload_blob(payload)
    if not blob:
        return False
    return any(hint in blob for hint in FOLLOW_GATE_THREAD_HINTS)


def _thread_payload_following_confirmed(payload: dict[str, Any] | None) -> bool:
    blob = _thread_payload_blob(payload)
    if not blob:
        return False
    return "following" in blob or "already following" in blob or "requested" in blob


def _is_verified_follow_state(state: str | None) -> bool:
    return str(state or "").strip().lower() in {"followed", "already-following"}


def prepare_external_link_stack(adb_path: str, serial: str, native_cfg: dict[str, Any]) -> None:
    """
    Best-effort emulator prep so Instagram CTAs can hand off to Chrome / WebView.

    - Whitelists Chrome, WebView, and Instagram from Doze (documented `dumpsys deviceidle`
      maintenance commands used in Android platform testing).
    - Optionally warms the default https handler once (see `warm_system_browser_for_intents`).
    """
    if not native_cfg.get("prepare_external_link_stack", True):
        return
    if not adb_path or not serial:
        return
    for pkg in (
        "com.android.chrome",
        "com.instagram.android",
        "com.google.android.webview",
    ):
        _run_command(
            [adb_path, "-s", serial, "shell", "dumpsys", "deviceidle", "whitelist", f"+{pkg}"],
            timeout=8.0,
        )
    if not native_cfg.get("warm_system_browser_for_intents", False):
        return
    _run_command(
        [
            adb_path,
            "-s",
            serial,
            "shell",
            "am",
            "start",
            "-W",
            "-a",
            "android.intent.action.VIEW",
            "-d",
            "about:blank",
        ],
        timeout=20.0,
    )
    time.sleep(0.6)
    _run_command(
        [adb_path, "-s", serial, "shell", "input", "keyevent", "4"],
        timeout=4.0,
    )


EXTERNAL_SHEET_HINT_PHRASES = (
    "you're leaving",
    "you are leaving",
    "leaving instagram",
    "about to leave",
    "leave instagram",
    "visit website",
    "external link",
    "open external",
)


def _xpath_literal(value: str) -> str:
    if '"' not in value:
        return f'"{value}"'
    if "'" not in value:
        return f"'{value}'"
    parts = value.split('"')
    quoted = []
    for i, part in enumerate(parts):
        if part:
            quoted.append(f'"{part}"')
        if i != len(parts) - 1:
            quoted.append("'\"'")
    return "concat(" + ", ".join(quoted) + ")"


def _contains_ci(attr: str, value: str) -> str:
    lower = value.lower()
    return (
        f"contains(translate({attr}, "
        f"'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), "
        f"{_xpath_literal(lower)})"
    )


def _dedupe_keep_order(values: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for value in values:
        if not value or value in seen:
            continue
        seen.add(value)
        out.append(value)
    return out


@dataclass
class InstagramNativeStackStatus:
    enabled: bool
    strategy: str
    appium_server_url: str
    package_name: str
    app_activity: str
    use_emulator: bool
    avd_name: str
    adb_path: str | None = None
    emulator_path: str | None = None
    appium_path: str | None = None
    android_sdk_root: str | None = None
    device_serial: str | None = None
    instagram_installed: bool | None = None
    appium_python_client: bool = False
    appium_server_reachable: bool = False
    ready: bool = False
    issues: list[str] = field(default_factory=list)
    next_steps: list[str] = field(default_factory=list)
    references: list[dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "strategy": self.strategy,
            "appium_server_url": self.appium_server_url,
            "package_name": self.package_name,
            "app_activity": self.app_activity,
            "use_emulator": self.use_emulator,
            "avd_name": self.avd_name,
            "adb_path": self.adb_path,
            "emulator_path": self.emulator_path,
            "appium_path": self.appium_path,
            "android_sdk_root": self.android_sdk_root,
            "device_serial": self.device_serial,
            "instagram_installed": self.instagram_installed,
            "appium_python_client": self.appium_python_client,
            "appium_server_reachable": self.appium_server_reachable,
            "ready": self.ready,
            "issues": self.issues,
            "next_steps": self.next_steps,
            "references": self.references,
        }


def inspect_instagram_native_stack(config: dict[str, Any]) -> InstagramNativeStackStatus:
    native = _native_config(config)

    status = InstagramNativeStackStatus(
        enabled=bool(native.get("enabled", False)),
        strategy=native.get("strategy", "android_appium"),
        appium_server_url=native.get("appium_server_url", "http://127.0.0.1:4723"),
        package_name=native.get("package_name", "com.instagram.android"),
        app_activity=native.get(
            "app_activity",
            "com.instagram.mainactivity.InstagramMainActivity",
        ),
        use_emulator=bool(native.get("use_emulator", True)),
        avd_name=native.get("avd_name", "Pixel_8_API_34"),
    )
    status.android_sdk_root = _resolve_android_sdk_root(config)
    status.adb_path = _resolve_adb_path(config)
    status.emulator_path = _resolve_emulator_path(config)
    status.appium_path = _resolve_appium_path(config)
    status.device_serial = _detect_first_device(status.adb_path)
    status.instagram_installed = _package_installed(
        status.adb_path,
        status.device_serial,
        status.package_name,
    )
    status.appium_python_client = _python_module_present("appium")
    status.appium_server_reachable = _http_ok(status.appium_server_url.rstrip("/") + "/status")

    if not status.enabled:
        status.issues.append("instagram_native.enabled is false in config.yaml.")
    if not status.android_sdk_root:
        status.issues.append("Android SDK was not found. Set instagram_native.android_sdk_root or ANDROID_HOME.")
    if not status.adb_path:
        status.issues.append("adb is not installed or not configured.")
    if status.use_emulator and not status.emulator_path:
        status.issues.append("Android emulator binary was not found.")
    if status.use_emulator and not status.avd_name:
        status.issues.append("No Android Virtual Device name is configured.")
    if not status.appium_python_client:
        status.issues.append("Python Appium client is missing. Run uv sync after updating dependencies.")
    if not status.appium_path and not status.appium_server_reachable:
        status.issues.append("Appium CLI is not installed and no Appium server is reachable.")
    if status.device_serial and status.instagram_installed is False:
        status.issues.append("Instagram Android app is not installed on the connected device/emulator.")
    if status.device_serial and not _android_boot_completed(status.adb_path, status.device_serial):
        status.issues.append("Connected Android device is present but has not finished booting yet.")

    status.ready = (
        status.enabled
        and status.strategy == "android_appium"
        and status.adb_path is not None
        and status.appium_python_client
        and (status.device_serial is not None or (status.use_emulator and status.emulator_path is not None))
        and (status.appium_server_reachable or status.appium_path is not None)
        and status.instagram_installed is not False
    )

    next_steps: list[str] = []
    if not status.enabled:
        next_steps.append("Set instagram_native.enabled: true in config.yaml.")
    if not status.android_sdk_root:
        next_steps.append("Install Android Studio command-line tools and set instagram_native.android_sdk_root.")
    if status.use_emulator and not status.emulator_path:
        next_steps.append("Install the Android emulator package and create the configured AVD.")
    if not status.device_serial and status.use_emulator:
        next_steps.append("Boot the configured Android emulator or connect a device over ADB.")
    if not status.appium_path and not status.appium_server_reachable:
        next_steps.append("Install Appium globally: npm install -g appium")
    if not status.appium_python_client:
        next_steps.append("Install the Appium Python client in the project environment.")
    if not status.appium_server_reachable:
        next_steps.append("Start Appium with ANDROID_HOME and ANDROID_SDK_ROOT pointed at the Android SDK.")
    if status.instagram_installed is False:
        next_steps.append("Install or sideload Instagram on the emulator and log in once with the ghost account.")
    if not next_steps:
        next_steps.append("Native Instagram stack is ready.")
    status.next_steps = next_steps
    status.references = [
        {
            "name": "Appium GitHub",
            "url": "https://github.com/appium/appium",
        },
        {
            "name": "Appium Python Client",
            "url": "https://github.com/appium/python-client",
        },
        {
            "name": "Maestro GitHub",
            "url": "https://github.com/mobile-dev-inc/Maestro",
        },
        {
            "name": "Android Emulator Docs",
            "url": "https://developer.android.com/studio/run/emulator",
        },
        {
            "name": "Android WebView — choosing a provider",
            "url": "https://developer.android.com/develop/ui/views/layout/webapps/webview-manage",
        },
        {
            "name": "Android Intents — VIEW (open URL)",
            "url": "https://developer.android.com/guide/components/intents-common#ViewUrl",
        },
    ]
    return status


class AndroidEmulatorManager:
    def __init__(self, config: dict[str, Any], status: InstagramNativeStackStatus):
        self.config = config
        self.status = status
        self._launched_here = False
        self._launched_serial: str | None = None

    async def ensure_device(self) -> str:
        return await asyncio.to_thread(self._ensure_device_sync)

    def _ensure_device_sync(self) -> str:
        serial = _detect_first_device(self.status.adb_path)
        if serial and _android_boot_completed(self.status.adb_path, serial):
            self._launched_here = False
            self._launched_serial = None
            prepare_external_link_stack(
                self.status.adb_path or "",
                serial,
                _native_config(self.config),
            )
            return serial

        if not self.status.use_emulator:
            raise RuntimeError("No Android device is connected and use_emulator is disabled.")
        if not self.status.emulator_path:
            raise RuntimeError("Android emulator binary is unavailable.")
        if not self.status.avd_name:
            raise RuntimeError("No AVD name is configured for instagram_native.")

        logger.info("Starting Android emulator for native Instagram pipeline...")
        launch_args = list(_native_config(self.config).get("emulator_launch_args", []))
        subprocess.Popen(
            [self.status.emulator_path, f"@{self.status.avd_name}", *launch_args],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        self._launched_here = True
        self._launched_serial = None

        deadline = time.time() + float(_native_config(self.config).get("boot_timeout_seconds", 240))
        while time.time() < deadline:
            serial = _detect_first_device(self.status.adb_path)
            if serial and _android_boot_completed(self.status.adb_path, serial):
                logger.info("Android emulator booted: %s", serial)
                self._launched_serial = serial
                prepare_external_link_stack(
                    self.status.adb_path or "",
                    serial,
                    _native_config(self.config),
                )
                return serial
            time.sleep(4)

        raise RuntimeError("Android emulator did not finish booting within the configured timeout.")

    async def shutdown_launched_emulator(self, serial: str | None = None) -> bool:
        return await asyncio.to_thread(self._shutdown_launched_emulator_sync, serial)

    def _shutdown_launched_emulator_sync(self, serial: str | None = None) -> bool:
        if not self._launched_here or not self.status.adb_path:
            return False
        target = (serial or self._launched_serial or "").strip()
        if not target.startswith("emulator-"):
            return False
        code, _, _ = _run_command(
            [self.status.adb_path, "-s", target, "emu", "kill"],
            timeout=15.0,
        )
        if code != 0:
            return False
        self._launched_here = False
        self._launched_serial = None
        return True

    async def open_url_in_app(self, serial: str, url: str, package_name: str) -> None:
        await asyncio.to_thread(self._open_url_in_app_sync, serial, url, package_name)

    def _open_url_in_app_sync(self, serial: str, url: str, package_name: str) -> None:
        if not self.status.adb_path:
            raise RuntimeError("adb is unavailable.")
        args = [
            self.status.adb_path,
            "-s",
            serial,
            "shell",
            "am",
            "start",
            "-W",
            "-a",
            "android.intent.action.VIEW",
            "-d",
            url,
            package_name,
        ]
        code, stdout, stderr = _run_command(args, timeout=30.0)
        if code != 0:
            raise RuntimeError(stderr or stdout or "adb deep link launch failed")


class AppiumServerManager:
    def __init__(self, status: InstagramNativeStackStatus):
        self.status = status

    async def ensure_running(self) -> None:
        await asyncio.to_thread(self._ensure_running_sync)

    def _ensure_running_sync(self) -> None:
        if _http_ok(self.status.appium_server_url.rstrip("/") + "/status"):
            return
        if not self.status.appium_path:
            raise RuntimeError("Appium server is not reachable and the Appium CLI is not installed.")

        parsed = urlparse(self.status.appium_server_url)
        host = parsed.hostname or "127.0.0.1"
        port = str(parsed.port or 4723)
        logger.info("Starting Appium server at %s:%s", host, port)
        env = os.environ.copy()
        if self.status.android_sdk_root:
            env["ANDROID_HOME"] = self.status.android_sdk_root
            env["ANDROID_SDK_ROOT"] = self.status.android_sdk_root
        subprocess.Popen(
            [self.status.appium_path, "--address", host, "--port", port],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            env=env,
        )

        deadline = time.time() + 30
        while time.time() < deadline:
            if _http_ok(self.status.appium_server_url.rstrip("/") + "/status"):
                return
            time.sleep(1)
        raise RuntimeError("Appium server did not become reachable in time.")


class AndroidInstagramController:
    def __init__(
        self,
        server_url: str,
        serial: str,
        package_name: str,
        app_activity: str,
        adb_path: str | None = None,
        driver_call_timeout_seconds: float = 1.5,
    ):
        self.server_url = server_url
        self.serial = serial
        self.package_name = package_name
        self.app_activity = app_activity
        self.adb_path = adb_path
        self.driver: Any = None
        self.AppiumBy = None
        self._screen_size_cache: tuple[int, int] | None = None
        self.driver_call_timeout_seconds = max(0.5, float(driver_call_timeout_seconds or 1.5))

    def _ensure_appium_settings_running(self) -> None:
        """Pre-start io.appium.settings so UiAutomator2 session creation doesn't time out."""
        if not self.adb_path:
            return
        code, stdout, _ = self._adb_shell("pidof", "io.appium.settings", timeout=4.0)
        if code == 0 and stdout.strip():
            return
        logger.info("Pre-starting Appium Settings app on %s...", self.serial)
        self._adb_shell(
            "am", "start", "-n", "io.appium.settings/.Settings",
            timeout=10.0,
        )
        time.sleep(2.0)

    def connect(self) -> None:
        from appium import webdriver
        from appium.options.android import UiAutomator2Options
        from appium.webdriver.common.appiumby import AppiumBy

        self._ensure_appium_settings_running()

        options = UiAutomator2Options()
        options.load_capabilities({
            "platformName": "Android",
            "appium:automationName": "UiAutomator2",
            "appium:deviceName": self.serial,
            "appium:udid": self.serial,
            "appium:appPackage": self.package_name,
            "appium:noReset": True,
            "appium:dontStopAppOnReset": True,
            "appium:newCommandTimeout": 300,
            "appium:autoGrantPermissions": True,
            "appium:uiautomator2ServerLaunchTimeout": 60000,
            "appium:uiautomator2ServerInstallTimeout": 60000,
        })

        last_error: Exception | None = None
        for attempt in range(1, 4):
            try:
                self.driver = webdriver.Remote(self.server_url, options=options)
                break
            except Exception as exc:
                last_error = exc
                logger.warning(
                    "Appium connect attempt %d/3 failed: %s", attempt, exc,
                )
                if attempt < 3:
                    self._ensure_appium_settings_running()
                    time.sleep(3.0)
        else:
            raise RuntimeError(
                f"Appium session creation failed after 3 attempts: {last_error}"
            ) from last_error

        self.AppiumBy = AppiumBy
        try:
            self.driver.implicitly_wait(0)
        except Exception:
            pass
        try:
            self.driver.update_settings({
                "waitForIdleTimeout": 0,
                "waitForSelectorTimeout": 1000,
                "actionAcknowledgmentTimeout": 500,
                "keyInjectionDelay": 0,
            })
            logger.info("Applied UiAutomator2 fast settings for dynamic Instagram surfaces.")
        except Exception as e:
            logger.warning("Could not update UiAutomator2 settings: %s", e)

    def close(self) -> None:
        if self.driver:
            try:
                self.driver.quit()
            except Exception:
                pass
            self.driver = None
            self.AppiumBy = None

    # ── ADB-level fallbacks (bypass UiAutomator2 entirely) ──────

    def _adb_shell(self, *shell_args: str, timeout: float = 10.0) -> tuple[int, str, str]:
        if not self.adb_path:
            return 1, "", "adb_path not set"
        args = [self.adb_path, "-s", self.serial, "shell", *shell_args]
        return _run_command(args, timeout=timeout)

    def _adb_tap(self, x: int, y: int) -> bool:
        code, _, _ = self._adb_shell("input", "tap", str(int(x)), str(int(y)))
        return code == 0

    def _adb_input_text(self, text: str) -> bool:
        escaped = text.replace(" ", "%s").replace("&", "\\&").replace("<", "\\<").replace(">", "\\>").replace(";", "\\;")
        code, _, _ = self._adb_shell("input", "text", escaped, timeout=3.0)
        return code == 0

    def _adb_input_text_keyevents(self, text: str) -> bool:
        keycodes = {
            **{chr(ord("a") + idx): 29 + idx for idx in range(26)},
            **{str(idx): 7 + idx for idx in range(10)},
            " ": 62,
            "-": 69,
        }
        normalized = re.sub(r"[_]+", " ", text.lower())
        typed_any = False
        for char in normalized:
            keycode = keycodes.get(char)
            if keycode is None:
                continue
            if not self._adb_keyevent(keycode):
                return False
            typed_any = True
            time.sleep(0.06)
        return typed_any

    def _adb_keyevent(self, keycode: int) -> bool:
        code, _, _ = self._adb_shell("input", "keyevent", str(keycode))
        return code == 0

    def _adb_get_clipboard_text(self) -> str:
        """Best-effort primary clipboard read via adb (optional; may be empty on locked-down builds)."""
        if not self.adb_path:
            return ""
        code, out, _ = self._adb_shell("cmd", "clipboard", "get-primary-clip", timeout=4.0)
        if code == 0 and out.strip():
            return out.strip()
        return ""

    def _adb_open_url(self, url: str) -> bool:
        code, _, _ = self._adb_shell(
            "am", "start", "-W",
            "-a", "android.intent.action.VIEW",
            "-d", url, self.package_name,
            timeout=30.0,
        )
        return code == 0

    def open_url_in_system_browser(self, url: str) -> bool:
        """
        Open a URL with the device's default ACTION_VIEW handler (typically Chrome).

        Instagram CTAs often use an in-app WebView / Custom Tabs path that can no-op on
        emulators; launching without a target package matches normal OS link resolution
        (see Android Intents: https://developer.android.com/guide/components/intents-common#ViewUrl ).
        """
        code, _, _ = self._adb_shell(
            "am",
            "start",
            "-W",
            "-a",
            "android.intent.action.VIEW",
            "-d",
            url,
            timeout=30.0,
        )
        return code == 0

    def adb_force_stop_instagram(self) -> bool:
        """Same effect as Settings → Apps → Instagram → Force stop."""
        code, _, _ = self._adb_shell("am", "force-stop", self.package_name, timeout=20.0)
        return code == 0

    def adb_launch_instagram_main(self) -> bool:
        """Cold-start Instagram on the configured launcher activity."""
        comp = f"{self.package_name}/{self.app_activity}"
        code, _, _ = self._adb_shell("am", "start", "-W", "-n", comp, timeout=45.0)
        return code == 0

    def restart_instagram_and_return_to_creator_dm(
        self,
        creator_handle: str,
        *,
        settle_seconds: float = 10.0,
    ) -> dict[str, Any]:
        """
        Force-stop Instagram, relaunch, deep-link to the creator profile, open Message → DM,
        and harvest thread payload. Clears emulator app lag the same way as a manual force stop.
        """
        had_driver = self.driver is not None
        self.close()
        if not self.adb_force_stop_instagram():
            return {"ok": False, "reason": "force-stop-failed", "thread_payload": {}}
        time.sleep(1.2)
        if not self.adb_launch_instagram_main():
            return {"ok": False, "reason": "launch-failed", "thread_payload": {}}
        time.sleep(max(4.0, float(settle_seconds)))
        handle = (creator_handle or "").strip().lstrip("@")
        if not handle:
            return {"ok": False, "reason": "no-creator-handle", "thread_payload": {}}
        if not self.open_creator_profile_direct(handle):
            return {"ok": False, "reason": "profile-open-failed", "thread_payload": {}}
        self.dismiss_profile_relationship_sheet()
        self.wait_for_profile_message_button(8.0)
        if not self.open_profile_message_thread_adb(2):
            return {"ok": False, "reason": "dm-thread-failed", "thread_payload": {}}
        time.sleep(2.0)
        self.wait_for_thread_or_request_surface(10.0)
        payload = self.wait_for_direct_thread_payload(10.0)
        if had_driver:
            try:
                self.connect()
            except Exception as exc:
                logger.warning("Appium reconnect after Instagram restart failed: %s", exc)
        return {"ok": True, "reason": "", "thread_payload": payload}

    def _find_all_xpath(self, xpath: str) -> list[Any]:
        if not self.driver or not self.AppiumBy:
            return []
        return self._run_driver_call(
            f"find_elements_xpath:{xpath[:80]}",
            lambda: list(self.driver.find_elements(self.AppiumBy.XPATH, xpath)),
            default=[],
        )

    def _find_all_id(self, resource_id: str) -> list[Any]:
        if not self.driver or not self.AppiumBy or not resource_id:
            return []
        return self._run_driver_call(
            f"find_elements_id:{resource_id}",
            lambda: list(self.driver.find_elements(self.AppiumBy.ID, resource_id)),
            default=[],
        )

    def _run_driver_call(
        self,
        label: str,
        fn,
        *,
        default: Any,
        timeout_seconds: float | None = None,
    ) -> Any:
        if not self.driver:
            return default
        timeout = max(0.2, float(timeout_seconds or self.driver_call_timeout_seconds))
        box: dict[str, Any] = {"value": default, "error": None}
        done = threading.Event()

        def _worker() -> None:
            try:
                box["value"] = fn()
            except Exception as exc:
                box["error"] = exc
            finally:
                done.set()

        thread = threading.Thread(target=_worker, name=f"instagram-native-{label[:32]}", daemon=True)
        thread.start()
        if not done.wait(timeout):
            logger.warning("Appium call timed out after %.1fs: %s", timeout, label)
            return default
        if box["error"] is not None:
            return default
        return box["value"]

    def _element_matches(
        self,
        el: Any,
        *,
        text: str | None = None,
        content_desc: str | None = None,
        clickable_only: bool = False,
    ) -> bool:
        try:
            if clickable_only and str(el.get_attribute("clickable")).lower() != "true":
                return False
        except Exception:
            if clickable_only:
                return False

        blob = self._element_blob(el).lower()
        if text and text.lower() not in blob:
            return False
        if content_desc:
            desc = (
                str(el.get_attribute("contentDescription") or "")
                or str(el.get_attribute("content-desc") or "")
            ).lower()
            if content_desc.lower() not in desc:
                return False
        return True

    def _query_first_id(
        self,
        resource_ids: list[str],
        *,
        text: str | None = None,
        content_desc: str | None = None,
        clickable_only: bool = False,
    ):
        for resource_id in resource_ids:
            for el in self._find_all_id(resource_id):
                if self._element_matches(
                    el,
                    text=text,
                    content_desc=content_desc,
                    clickable_only=clickable_only,
                ):
                    return el
        return None

    def has_any_id(self, resource_ids: list[str]) -> bool:
        return any(self._find_all_id(resource_id) for resource_id in resource_ids)

    def wait_for_ids(
        self,
        resource_ids: list[str],
        timeout_seconds: float = 8.0,
        *,
        require_all: bool = False,
    ) -> bool:
        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            if require_all:
                if all(self._find_all_id(resource_id) for resource_id in resource_ids):
                    return True
            elif self.has_any_id(resource_ids):
                return True
            time.sleep(0.6)
        return False

    def _query_first(
        self,
        labels: list[str],
        *,
        clickable_only: bool = False,
        resource_id_terms: list[str] | None = None,
        exact_first: bool = True,
    ):
        labels = [label.strip() for label in labels if label and label.strip()]
        resource_id_terms = [term.strip() for term in (resource_id_terms or []) if term and term.strip()]
        base_conditions = ['@clickable="true"'] if clickable_only else []

        if exact_first:
            for label in labels:
                literal = _xpath_literal(label)
                conditions = [*base_conditions, f"(@text={literal} or @content-desc={literal})"]
                xpath = "//*[" + " and ".join(conditions) + "]"
                elems = self._find_all_xpath(xpath)
                if elems:
                    return elems[0]

        for label in labels:
            expr = (
                _contains_ci("@text", label)
                + " or "
                + _contains_ci("@content-desc", label)
                + " or "
                + _contains_ci("@resource-id", label)
            )
            conditions = [*base_conditions, f"({expr})"]
            xpath = "//*[" + " and ".join(conditions) + "]"
            elems = self._find_all_xpath(xpath)
            if elems:
                return elems[0]

        for term in resource_id_terms:
            expr = _contains_ci("@resource-id", term)
            conditions = [*base_conditions, f"({expr})"]
            xpath = "//*[" + " and ".join(conditions) + "]"
            elems = self._find_all_xpath(xpath)
            if elems:
                return elems[0]
        return None

    def current_package(self) -> str:
        if self.driver:
            package = self._run_driver_call(
                "current_package",
                lambda: self.driver.current_package or "",
                default="",
                timeout_seconds=1.0,
            )
            if package:
                return package
        if self.adb_path:
            code, stdout, _ = self._adb_shell("dumpsys", "window", "windows", timeout=8.0)
            if code == 0:
                match = re.search(r"u0\s+([A-Za-z0-9._]+)/", stdout)
                if match:
                    return match.group(1)
        return ""

    def current_activity(self) -> str:
        if self.driver:
            activity = self._run_driver_call(
                "current_activity",
                lambda: self.driver.current_activity or "",
                default="",
                timeout_seconds=1.0,
            )
            if activity:
                return activity
        if self.adb_path:
            code, stdout, _ = self._adb_shell("dumpsys", "window", "windows", timeout=8.0)
            if code == 0:
                match = re.search(r"mCurrentFocus=.*? ([A-Za-z0-9._]+)/([A-Za-z0-9.$_]+)", stdout)
                if match:
                    return match.group(2)
        return ""

    def current_contexts(self) -> list[str]:
        if not self.driver:
            return []
        return self._run_driver_call(
            "current_contexts",
            lambda: list(getattr(self.driver, "contexts", None) or []),
            default=[],
            timeout_seconds=1.0,
        )

    def tap_any(
        self,
        labels: list[str],
        *,
        clickable_only: bool = False,
        resource_id_terms: list[str] | None = None,
        exact_first: bool = True,
    ) -> bool:
        el = self._query_first(
            labels,
            clickable_only=clickable_only,
            resource_id_terms=resource_id_terms,
            exact_first=exact_first,
        )
        if not el:
            return False
        try:
            el.click()
            return True
        except Exception:
            return False

    def tap_exact_id(
        self,
        resource_ids: list[str],
        *,
        text: str | None = None,
        content_desc: str | None = None,
        clickable_only: bool = False,
    ) -> bool:
        el = self._query_first_id(
            resource_ids,
            text=text,
            content_desc=content_desc,
            clickable_only=clickable_only,
        )
        if not el:
            return False
        try:
            el.click()
            return True
        except Exception:
            return False

    def dismiss_transient_dialogs(self) -> int:
        dismissed = 0
        for _ in range(3):
            if not self.tap_any(DEFAULT_DIALOG_BUTTONS, clickable_only=True):
                break
            dismissed += 1
            time.sleep(1)
        return dismissed

    def dump_page_source(self) -> str:
        if not self.driver:
            return ""
        return self._run_driver_call(
            "page_source",
            lambda: self.driver.page_source or "",
            default="",
            timeout_seconds=max(1.0, self.driver_call_timeout_seconds + 0.5),
        )

    def _adb_dump_ui_xml(self) -> str:
        if not self.adb_path:
            return ""
        try:
            code, _, _ = self._adb_shell("uiautomator", "dump", "/sdcard/signal_window.xml", timeout=8.0)
            if code != 0:
                return ""
            code, stdout, _ = self._adb_shell("cat", "/sdcard/signal_window.xml", timeout=8.0)
            if code != 0:
                return ""
            return stdout if stdout.lstrip().startswith("<?xml") else ""
        except Exception:
            return ""

    def _adb_nodes(self) -> list[dict[str, str]]:
        return _extract_ui_nodes(self._adb_dump_ui_xml())

    def _adb_has_any_id(self, resource_ids: list[str]) -> bool:
        wanted = set(resource_ids)
        if not wanted:
            return False
        return any(node.get("resource_id") in wanted for node in self._adb_nodes())

    def _adb_has_any_visible_text(self, terms: list[str]) -> bool:
        lower_terms = [term.lower() for term in terms if term]
        if not lower_terms:
            return False
        blob = "\n".join(_extract_text_blobs(self._adb_dump_ui_xml())).lower()
        return any(term in blob for term in lower_terms)

    def _adb_query_first_node(
        self,
        resource_ids: list[str] | None = None,
        *,
        text: str | None = None,
        content_desc: str | None = None,
        clickable_only: bool = False,
    ) -> dict[str, str] | None:
        wanted = set(resource_ids or [])
        text_low = (text or "").lower()
        desc_low = (content_desc or "").lower()
        for node in self._adb_nodes():
            rid = (node.get("resource_id") or "").strip()
            label = (node.get("text") or "").strip().lower()
            desc = (node.get("content_desc") or "").strip().lower()
            clickable = (node.get("clickable") or "").strip().lower() == "true"
            if wanted and rid not in wanted:
                continue
            if clickable_only and not clickable:
                continue
            if text_low and text_low not in label and text_low not in desc:
                continue
            if desc_low and desc_low not in desc and desc_low not in label:
                continue
            return node
        return None

    def _adb_query_nodes(
        self,
        resource_ids: list[str] | None = None,
        *,
        text_terms: list[str] | None = None,
        content_desc_terms: list[str] | None = None,
        clickable_only: bool = False,
    ) -> list[dict[str, str]]:
        wanted = set(resource_ids or [])
        text_terms_low = [term.lower() for term in (text_terms or []) if term]
        desc_terms_low = [term.lower() for term in (content_desc_terms or []) if term]
        matches: list[dict[str, str]] = []
        for node in self._adb_nodes():
            rid = (node.get("resource_id") or "").strip()
            label = (node.get("text") or "").strip().lower()
            desc = (node.get("content_desc") or "").strip().lower()
            clickable = (node.get("clickable") or "").strip().lower() == "true"
            if wanted and rid not in wanted:
                continue
            if clickable_only and not clickable:
                continue
            if text_terms_low and not any(term in label or term in desc for term in text_terms_low):
                continue
            if desc_terms_low and not any(term in desc or term in label for term in desc_terms_low):
                continue
            matches.append(node)
        return matches

    def _adb_label(self, node: dict[str, str] | None) -> str:
        if not node:
            return ""
        return (node.get("text") or node.get("content_desc") or node.get("resource_id") or "").strip()

    def _adb_tap_node(self, node: dict[str, str] | None) -> bool:
        if not node:
            return False
        center = _bounds_center(node.get("bounds") or "")
        if not center:
            return False
        return self._adb_tap(center[0], center[1])

    def visible_texts(self) -> list[str]:
        xml = self.dump_page_source()
        texts = _extract_text_blobs(xml)
        if texts:
            return texts
        return _extract_text_blobs(self._adb_dump_ui_xml())

    def visible_text_snapshot(self) -> str:
        blobs = self.visible_texts()
        return "\n".join(blobs[:250])

    def visible_links(self) -> list[str]:
        return _extract_links_from_texts(self.visible_texts())

    def current_nodes(self) -> list[dict[str, str]]:
        xml = self.dump_page_source()
        nodes = _extract_ui_nodes(xml)
        if nodes:
            return nodes
        return self._adb_nodes()

    def has_any_visible_text(self, terms: list[str]) -> bool:
        lower_terms = [term.lower() for term in terms if term]
        if not lower_terms:
            return False
        blob = "\n".join(self.visible_texts()).lower()
        return any(term in blob for term in lower_terms)

    def wait_for_any_visible_text(self, terms: list[str], timeout_seconds: float = 8.0) -> bool:
        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            if self.has_any_visible_text(terms):
                return True
            time.sleep(0.7)
        return False

    def swipe_vertical(self, direction: str = "up", times: int = 1) -> None:
        if not self.driver:
            return
        size = self.driver.get_window_size()
        width = size.get("width", 1080)
        height = size.get("height", 1920)
        x = int(width * 0.5)
        if direction == "up":
            start_y = int(height * 0.78)
            end_y = int(height * 0.28)
        else:
            start_y = int(height * 0.32)
            end_y = int(height * 0.82)
        for _ in range(times):
            try:
                self.driver.swipe(x, start_y, x, end_y, 700)
            except Exception:
                try:
                    self.driver.execute_script(
                        "mobile: swipeGesture",
                        {
                            "left": int(width * 0.2),
                            "top": int(height * 0.2),
                            "width": int(width * 0.6),
                            "height": int(height * 0.6),
                            "direction": direction,
                            "percent": 0.75,
                        },
                    )
                except Exception:
                    pass
            time.sleep(0.8)

    def _window_size(self) -> tuple[int, int]:
        if self._screen_size_cache:
            return self._screen_size_cache
        if self.adb_path:
            code, stdout, _ = self._adb_shell("wm", "size")
            if code == 0:
                match = re.search(r"Physical size:\s*(\d+)x(\d+)", stdout)
                if match:
                    self._screen_size_cache = (int(match.group(1)), int(match.group(2)))
                    return self._screen_size_cache
        if not self.driver:
            return 1080, 1920
        size = self.driver.get_window_size()
        self._screen_size_cache = (int(size.get("width", 1080)), int(size.get("height", 1920)))
        return self._screen_size_cache

    def tap_point(self, x: int, y: int) -> bool:
        if not self.driver:
            return self._adb_tap(x, y)
        try:
            self.driver.execute_script("mobile: clickGesture", {"x": int(x), "y": int(y)})
            return True
        except Exception:
            try:
                self.driver.tap([(int(x), int(y))])
                return True
            except Exception:
                return self._adb_tap(x, y)

    def tap_reel_comment_hotspots(self) -> bool:
        width, height = self._window_size()
        center_x = int(width * 0.5)
        center_y = int(height * 0.5)
        hotspot_points = [
            (int(width * 0.92), int(height * 0.64)),
            (int(width * 0.90), int(height * 0.69)),
            (int(width * 0.52), int(height * 0.93)),
            (int(width * 0.36), int(height * 0.93)),
        ]
        # Some reels hide the chrome until the surface is tapped once.
        self.tap_point(center_x, center_y)
        time.sleep(0.8)
        for x, y in hotspot_points:
            if not self.tap_point(x, y):
                continue
            time.sleep(1.0)
            if self._has_comment_surface_signal():
                return True
        return self._has_comment_surface_signal()

    def is_reel_surface(self) -> bool:
        activity = self.current_activity().lower()
        if "clips" in activity or "reel" in activity:
            return True
        if self.has_any_id(REEL_PROFILE_IDS):
            return True
        if self.has_any_id(REEL_COMMENT_ENTRY_IDS):
            return True
        return False

    def is_comment_sheet_surface(self) -> bool:
        if self._has_comment_surface_signal():
            return True
        if self.has_any_visible_text(COMMENT_SHEET_HINTS):
            return True
        # Check if any EditText is now visible — the comment composer may have
        # opened even if the sheet IDs are not in the page source.
        edits = self._find_all_xpath(
            '//*[@class="android.widget.EditText" and @enabled="true"]'
        )
        if edits and self.has_any_visible_text(["Post", "Send", "comment", "Comment"]):
            return True
        return False

    def _has_comment_surface_signal(self) -> bool:
        if self.has_any_id(COMMENT_SHEET_IDS) or self.has_any_id(COMMENT_EDITTEXT_IDS):
            return True
        if self.has_any_id(COMMENT_POST_IDS):
            return True
        edits = self._find_all_xpath(
            '//*[@enabled="true" and (@class="android.widget.EditText" or @class="android.widget.AutoCompleteTextView")]'
        )
        return bool(edits)

    def is_profile_surface(self) -> bool:
        return self.has_any_id(PROFILE_SURFACE_IDS) or self._adb_has_any_id(PROFILE_SURFACE_IDS)

    def is_profile_relationship_sheet_surface(self) -> bool:
        if self._adb_has_any_id(PROFILE_RELATIONSHIP_SHEET_IDS):
            return True
        return self._adb_has_any_visible_text(["Unfollow", "Add to favorites", "Mute", "Restrict"])

    def dismiss_profile_relationship_sheet(self) -> bool:
        if not self.is_profile_relationship_sheet_surface():
            return False
        dismissed = False
        deadline = time.time() + 5.0
        while time.time() < deadline and self.is_profile_relationship_sheet_surface():
            dimmer = self._adb_query_first_node(
                ["com.instagram.android:id/background_dimmer"],
                clickable_only=True,
            )
            if dimmer and self._adb_tap_node(dimmer):
                dismissed = True
                time.sleep(0.8)
                continue
            self.press_back()
            dismissed = True
            time.sleep(0.8)
        return dismissed

    def is_direct_thread_surface(self) -> bool:
        # Original strict check: all IDs present
        if all(self._find_all_id(resource_id) for resource_id in THREAD_SURFACE_IDS):
            return True
        # Relaxed: at least one thread ID present AND thread-like text visible
        if self.has_any_id(THREAD_SURFACE_IDS) and self.has_any_visible_text(THREAD_SURFACE_HINTS):
            return True
        # Broader: the composer or message list alone is strong evidence
        if self.has_any_id(THREAD_COMPOSER_IDS) or self.has_any_id(THREAD_MESSAGE_TEXT_IDS):
            return True
        if self._adb_has_any_id(THREAD_SURFACE_IDS) or self._adb_has_any_id(THREAD_COMPOSER_IDS) or self._adb_has_any_id(THREAD_MESSAGE_TEXT_IDS):
            return True
        return False

    def is_external_link_confirm_surface(self) -> bool:
        if self.has_any_id(EXTERNAL_CONFIRM_TITLE_IDS):
            return True
        if self._adb_has_any_id(EXTERNAL_CONFIRM_TITLE_IDS):
            return True
        if self.has_any_visible_text(["You're leaving messaging"]):
            if self.has_any_id(EXTERNAL_CONFIRM_PRIMARY_IDS):
                return True
            if self._adb_has_any_id(EXTERNAL_CONFIRM_PRIMARY_IDS):
                return True
        blob = " ".join(self.visible_texts()).lower()
        if any(hint in blob for hint in EXTERNAL_SHEET_HINT_PHRASES):
            if self.has_any_id(EXTERNAL_CONFIRM_PRIMARY_IDS) or self._adb_has_any_id(
                EXTERNAL_CONFIRM_PRIMARY_IDS
            ):
                return True
            if self.has_any_visible_text(
                ["Continue", "Open link", "Open Link", "Visit site", "Visit website"]
            ) or self._adb_has_any_visible_text(
                ["Continue", "Open link", "Open Link", "Visit site", "Visit website"]
            ):
                return True
        return False

    def is_in_app_browser_surface(self) -> bool:
        activity = self.current_activity().lower()
        if "browserlite" in activity or "inappbrowser" in activity:
            return True
        if self.has_any_id(IN_APP_BROWSER_SURFACE_IDS):
            return True
        return self._adb_has_any_id(IN_APP_BROWSER_SURFACE_IDS)

    def in_app_browser_domain(self) -> str | None:
        el = self._query_first_id(IN_APP_BROWSER_DOMAIN_IDS)
        if el:
            value = self._element_label(el)
            if value:
                return value
        for node in self.current_nodes():
            rid = node.get("resource_id") or ""
            if rid not in IN_APP_BROWSER_DOMAIN_IDS:
                continue
            for key in ("text", "content_desc"):
                t = (node.get(key) or "").strip()
                if t:
                    return t
        return None

    def thread_requires_follow(self) -> bool:
        return self.has_any_visible_text(["You don't follow each other on Instagram"]) and self.has_any_id(
            THREAD_CONTEXT_PROFILE_IDS
        )

    def follow_from_thread_context(self) -> str:
        if not self.thread_requires_follow():
            return "not-needed"
        if not self.tap_exact_id(THREAD_CONTEXT_PROFILE_IDS, text="View profile", clickable_only=True):
            return "view-profile-not-found"
        if not self.wait_for_profile_surface("", timeout_seconds=6.0):
            return "profile-not-opened"
        follow_state = self.follow_creator_from_profile()
        self.press_back()
        time.sleep(1.5)
        return follow_state

    def is_message_request_surface(self) -> bool:
        if self.has_any_id(MESSAGE_REQUEST_TITLE_IDS):
            return True
        if self.has_any_visible_text(["Accept message request"]) and self.has_any_id(MESSAGE_REQUEST_ACCEPT_IDS):
            return True
        if self._adb_has_any_id(MESSAGE_REQUEST_TITLE_IDS) or self._adb_has_any_id(MESSAGE_REQUEST_ACCEPT_IDS):
            return True
        return self._adb_has_any_visible_text(["Accept message request"])

    def accept_message_request(self) -> bool:
        if not self.is_message_request_surface():
            return False
        accepted = self.tap_exact_id(
            MESSAGE_REQUEST_ACCEPT_IDS,
            content_desc="Accept",
            clickable_only=True,
        ) or self.tap_exact_id(
            MESSAGE_REQUEST_ACCEPT_IDS,
            text="Accept",
            clickable_only=True,
        ) or self.tap_any(["Accept"], clickable_only=True, exact_first=False)
        if not accepted:
            accepted = self._adb_tap_node(
                self._adb_query_first_node(
                    MESSAGE_REQUEST_ACCEPT_IDS,
                    text="Accept",
                    content_desc="Accept",
                    clickable_only=True,
                )
            )
        if not accepted:
            return False
        deadline = time.time() + 6.0
        while time.time() < deadline:
            if not self.is_message_request_surface():
                return True
            time.sleep(0.6)
        return not self.is_message_request_surface()

    def surface_mentions_creator(self, expected_handle: str) -> bool:
        if not expected_handle:
            return True
        expected = expected_handle.lower().lstrip("@")
        source = self.dump_page_source().lower()
        if expected in source:
            return True
        return expected in "\n".join(self.visible_texts()).lower()

    def open_comment_sheet(self) -> bool:
        if self._has_comment_surface_signal():
            return True

        # Reels are the least reliable surface for UiAutomator2 introspection.
        # Try pure ADB taps first so we can open the sheet even if selector
        # queries are laggy or blocked by reel playback.
        if self.open_comment_sheet_via_adb():
            return True

        self.dismiss_transient_dialogs()
        attempts: list[bool] = []

        attempts.append(self.tap_exact_id(REEL_COMMENT_ENTRY_IDS, clickable_only=True))
        if any(attempts) and (self.wait_for_ids(COMMENT_SHEET_IDS, timeout_seconds=2.5) or self._has_comment_surface_signal()):
            return True

        attempts.append(
            self.tap_any(
                DEFAULT_COMMENT_BUTTONS,
                clickable_only=True,
                resource_id_terms=COMMENT_ENTRY_RESOURCE_TERMS,
                exact_first=False,
            )
        )
        if attempts[-1] and (self.wait_for_ids(COMMENT_SHEET_IDS, timeout_seconds=2.5) or self._has_comment_surface_signal()):
            return True

        comment_xpath = (
            '//*[@clickable="true" and ('
            + _contains_ci('@text', 'comment')
            + ' or '
            + _contains_ci('@content-desc', 'comment')
            + ' or '
            + _contains_ci('@resource-id', 'comment')
            + ' or '
            + _contains_ci('@text', 'reply')
            + ' or '
            + _contains_ci('@content-desc', 'reply')
            + ')]'
        )
        for el in self._find_all_xpath(comment_xpath)[:6]:
            try:
                el.click()
                time.sleep(1.0)
                if self._has_comment_surface_signal():
                    return True
            except Exception:
                continue

        if self.tap_reel_comment_hotspots():
            return True

        # Final fallback: ADB coordinate taps on the comment icon area.
        # The Reels comment icon is typically in the right action rail.
        # Wake the reel chrome with a center tap first, then target the
        # comment icon at known percentage positions via raw ADB input.
        width, height = self._window_size()
        self._adb_tap(int(width * 0.5), int(height * 0.5))
        time.sleep(1.0)
        adb_comment_points = [
            (int(width * 0.93), int(height * 0.58)),
            (int(width * 0.93), int(height * 0.63)),
            (int(width * 0.93), int(height * 0.53)),
            (int(width * 0.50), int(height * 0.94)),
        ]
        for x, y in adb_comment_points:
            self._adb_tap(x, y)
            time.sleep(1.2)
            if self._has_comment_surface_signal():
                return True
            # Also check if an EditText appeared even without sheet IDs
            edits = self._find_all_xpath('//*[@class="android.widget.EditText"]')
            if edits:
                return True
        return self._has_comment_surface_signal()

    def open_comment_sheet_via_adb(self) -> bool:
        width, height = self._window_size()
        tapped_any = False
        wake_points = [
            (int(width * 0.50), int(height * 0.50)),
            (int(width * 0.50), int(height * 0.56)),
        ]
        comment_points = [
            (int(width * 0.94), int(height * 0.52)),
            (int(width * 0.94), int(height * 0.56)),
            (int(width * 0.93), int(height * 0.58)),
            (int(width * 0.93), int(height * 0.63)),
            (int(width * 0.93), int(height * 0.68)),
            (int(width * 0.94), int(height * 0.72)),
            (int(width * 0.91), int(height * 0.63)),
            (int(width * 0.28), int(height * 0.93)),
            (int(width * 0.44), int(height * 0.93)),
            (int(width * 0.52), int(height * 0.94)),
            (int(width * 0.68), int(height * 0.93)),
            (int(width * 0.36), int(height * 0.94)),
        ]
        for x, y in wake_points:
            tapped_any = self._adb_tap(x, y) or tapped_any
            time.sleep(0.4)
        for x, y in comment_points:
            tapped_any = self._adb_tap(x, y) or tapped_any
            time.sleep(0.35)
        time.sleep(0.8)
        return tapped_any

    def type_comment(self, text: str) -> bool:
        if not self.driver or not self.AppiumBy:
            # Driver unavailable — try pure ADB typing as last resort
            return self._adb_type_comment(text)

        deadline = time.time() + 4.0
        while time.time() < deadline:
            xpaths = [
                '//*[@class="android.widget.EditText" and @focused="true"]',
                '//*[@class="android.widget.EditText" and @enabled="true"]',
                '//*[@class="android.widget.AutoCompleteTextView" and @focused="true"]',
                '//*[@class="android.widget.AutoCompleteTextView" and @enabled="true"]',
                f'//*[{_contains_ci("@text", "comment")} or {_contains_ci("@content-desc", "comment")}]',
            ]
            candidates: list[Any] = []
            seen_ids: set[str] = set()

            def add_candidate(el: Any) -> None:
                key = getattr(el, "id", None) or repr(el)
                if key in seen_ids:
                    return
                seen_ids.add(key)
                candidates.append(el)

            for resource_id in COMMENT_EDITTEXT_IDS:
                for el in self._find_all_id(resource_id):
                    add_candidate(el)

            for xpath in xpaths:
                for el in self._find_all_xpath(xpath):
                    add_candidate(el)

            active = self._run_driver_call(
                "active_element",
                lambda: self.driver.switch_to.active_element,
                default=None,
                timeout_seconds=1.0,
            )
            if active:
                add_candidate(active)

            for target in candidates:
                try:
                    target.click()
                except Exception:
                    continue

                time.sleep(0.4)
                followups = [target]
                focused = self._find_all_xpath(
                    '//*[@focused="true" and (@class="android.widget.EditText" or @class="android.widget.AutoCompleteTextView")]'
                )
                followups = [*focused, *followups]

                for field in followups:
                    try:
                        field.clear()
                    except Exception:
                        pass
                    try:
                        field.send_keys(text)
                        return True
                    except Exception:
                        continue

            time.sleep(0.5)

        # Appium send_keys failed on every candidate — fall back to ADB input.
        logger.info("Appium type_comment failed; falling back to ADB input text.")
        return self._adb_type_comment(text)

    def _adb_type_comment(self, text: str) -> bool:
        """Type into the currently focused field using raw ADB input."""
        # Tap the comment input area to make sure it is focused.
        # Instagram's comment composer is typically at the bottom of the sheet.
        width, height = self._window_size()
        focus_points = [
            (int(width * 0.18), int(height * 0.87)),
            (int(width * 0.50), int(height * 0.87)),
            (int(width * 0.80), int(height * 0.87)),
            (int(width * 0.24), int(height * 0.92)),
            (int(width * 0.40), int(height * 0.92)),
            (int(width * 0.58), int(height * 0.92)),
        ]
        for x, y in focus_points:
            self._adb_tap(x, y)
            time.sleep(0.5)
            if self._adb_input_text(text) or self._adb_input_text_keyevents(text):
                time.sleep(0.4)
                return True
        return False

    def submit_comment_via_adb(self, text: str) -> bool:
        opened = self.open_comment_sheet_via_adb()
        if not opened:
            logger.info("ADB comment path could not verify an opened sheet; continuing with a blind composer attempt.")
        typed = self._adb_type_comment(text)
        if not typed:
            self.open_comment_sheet_via_adb()
            typed = self._adb_type_comment(text)
        if not typed:
            return False
        width, height = self._window_size()
        post_points = [
            (int(width * 0.93), int(height * 0.92)),
            (int(width * 0.89), int(height * 0.92)),
            (int(width * 0.95), int(height * 0.88)),
        ]
        for x, y in post_points:
            self._adb_tap(x, y)
            time.sleep(0.5)
        self._adb_keyevent(66)
        time.sleep(1.5)
        return True

    def send_thread_message(self, text: str) -> bool:
        """Type *text* into the DM composer and tap Send / press Enter."""
        if not self.is_direct_thread_surface():
            return False
        composer = self._query_first_id(THREAD_COMPOSER_IDS)
        if not composer:
            composers = self._find_all_xpath(
                '//*[@class="android.widget.EditText" and @enabled="true"]'
            )
            if composers:
                composer = composers[0]
        if composer:
            try:
                composer.click()
                time.sleep(0.4)
                composer.clear()
                composer.send_keys(text)
                time.sleep(0.3)
            except Exception:
                composer = None
        if not composer:
            adb_node = self._adb_query_first_node(THREAD_COMPOSER_IDS, clickable_only=False)
            if not adb_node:
                adb_nodes = [
                    n for n in self.current_nodes()
                    if n.get("class") in (
                        "android.widget.EditText",
                        "android.widget.AutoCompleteTextView",
                    )
                    and (n.get("enabled") or "").lower() == "true"
                ]
                adb_node = adb_nodes[0] if adb_nodes else None
            if adb_node:
                self._adb_tap_node(adb_node)
                time.sleep(0.4)
            else:
                width, height = self._window_size()
                self._adb_tap(int(width * 0.35), int(height * 0.93))
                time.sleep(0.4)
            if not (self._adb_input_text(text) or self._adb_input_text_keyevents(text)):
                return False
        # Tap Send button or press Enter
        sent = self.tap_any(["Send"], clickable_only=True, exact_first=True)
        if not sent:
            send_node = self._adb_query_first_node(
                None, text="Send", content_desc="Send", clickable_only=True
            )
            if send_node:
                sent = self._adb_tap_node(send_node)
        if not sent:
            self._adb_keyevent(66)
        time.sleep(1.5)
        return True

    def submit_comment(self, text: str) -> bool:
        if self.adb_path:
            logger.info("Trying pure ADB reel comment submission.")
            try:
                if self.submit_comment_via_adb(text):
                    return True
            except Exception as e:
                logger.info("ADB-first comment path failed: %s", e)
        if not self.open_comment_sheet():
            logger.info("open_comment_sheet failed; cannot submit comment.")
            return False
        if not self.type_comment(text):
            logger.info("type_comment failed; cannot submit comment.")
            return False
        time.sleep(0.5)
        if self.tap_exact_id(COMMENT_POST_IDS, content_desc="Post", clickable_only=True):
            return True
        # Try Appium press enter
        self.press_enter()
        time.sleep(0.8)
        # If post button and enter both failed, try ADB keyevent ENTER
        self._adb_keyevent(66)
        time.sleep(0.8)
        return True

    def press_enter(self) -> None:
        if self.driver:
            try:
                for action in ("send", "done", "go"):
                    try:
                        self.driver.execute_script("mobile: performEditorAction", {"action": action})
                        return
                    except Exception:
                        continue
            except Exception:
                pass
            if hasattr(self.driver, "press_keycode"):
                try:
                    self.driver.press_keycode(66)
                    return
                except Exception:
                    pass
        # ADB fallback for ENTER keyevent
        self._adb_keyevent(66)

    def press_back(self) -> None:
        if self.driver and hasattr(self.driver, "back"):
            try:
                self.driver.back()
                return
            except Exception:
                pass
        self._adb_keyevent(4)  # KEYCODE_BACK

    def close_comment_sheet(self) -> None:
        if self.is_comment_sheet_surface():
            self.press_back()
            time.sleep(1.0)

    def screenshot(self, label: str) -> str | None:
        if not self.driver:
            return None
        out_dir = Path(tempfile.gettempdir()) / "signal-instagram-native"
        out_dir.mkdir(parents=True, exist_ok=True)
        safe = re.sub(r"[^a-zA-Z0-9._-]+", "-", label).strip("-") or "screen"
        path = out_dir / f"{safe}-{int(time.time())}.png"
        try:
            self.driver.get_screenshot_as_file(str(path))
            return str(path)
        except Exception:
            return None

    def capture_surface_snapshot(self, label: str = "native") -> dict[str, Any]:
        texts = self.visible_texts()
        links = self.visible_links()
        return {
            "label": label,
            "package": self.current_package(),
            "activity": self.current_activity(),
            "contexts": self.current_contexts(),
            "texts": texts,
            "links": links,
            "screenshot": self.screenshot(label),
        }

    def _candidate_elements(self) -> list[Any]:
        return self._find_all_xpath('//*[@clickable="true" and (@text or @content-desc)]')

    def _element_blob(self, el: Any) -> str:
        values = [
            el.get_attribute("text"),
            el.get_attribute("contentDescription"),
            el.get_attribute("content-desc"),
            el.get_attribute("resourceId"),
            el.get_attribute("resource-id"),
        ]
        return " ".join(v for v in values if v).strip()

    def _element_label(self, el: Any) -> str:
        values = [
            getattr(el, "text", None),
            el.get_attribute("text"),
            el.get_attribute("contentDescription"),
            el.get_attribute("content-desc"),
        ]
        for value in values:
            cleaned = re.sub(r"\s+", " ", str(value or "")).strip()
            if cleaned:
                return cleaned
        resource_id = (
            str(el.get_attribute("resourceId") or "")
            or str(el.get_attribute("resource-id") or "")
        ).strip()
        return resource_id

    def open_inbox(self) -> bool:
        self.dismiss_transient_dialogs()
        if self.tap_any(
            DEFAULT_INBOX_HINTS,
            clickable_only=True,
            resource_id_terms=["direct", "inbox", "messenger", "message"],
        ):
            return True
        if self.tap_any(
            ["Send message", "Message", "View messages"],
            clickable_only=True,
            resource_id_terms=["direct", "thread"],
        ):
            return True
        return False

    def open_creator_profile_from_reel(self, expected_handle: str) -> bool:
        if self.is_profile_surface() and self.surface_mentions_creator(expected_handle):
            return True

        self.close_comment_sheet()

        # Strategy 1: Appium element-based click on username / profile pic
        if self.is_reel_surface() or self.has_any_id(REEL_PROFILE_IDS):
            username_button = self._query_first_id(
                ["com.instagram.android:id/clips_author_username"],
                text=expected_handle.lstrip("@") if expected_handle else None,
                clickable_only=True,
            )
            target = username_button or self._query_first_id(
                ["com.instagram.android:id/clips_author_profile_pic"],
                content_desc=expected_handle.lstrip("@") if expected_handle else None,
                clickable_only=True,
            )
            if target:
                try:
                    target.click()
                    if self.wait_for_profile_surface(expected_handle, timeout_seconds=6.0):
                        return True
                except Exception:
                    pass

            # Strategy 2: ADB tap on the username area (bottom-left of reel).
            # On the Reels clips surface the creator name sits at roughly
            # x=10-30%, y=88-92% of the screen.
            width, height = self._window_size()
            self._adb_tap(int(width * 0.5), int(height * 0.5))  # wake chrome
            time.sleep(0.6)
            profile_tap_points = [
                (int(width * 0.12), int(height * 0.89)),
                (int(width * 0.20), int(height * 0.89)),
                (int(width * 0.12), int(height * 0.92)),
            ]
            for x, y in profile_tap_points:
                self._adb_tap(x, y)
                if self.wait_for_profile_surface(expected_handle, timeout_seconds=4.0):
                    return True

        # Strategy 3: ADB deep-link directly to the creator's profile URL.
        # This bypasses the reel surface entirely.
        if expected_handle:
            handle = expected_handle.lstrip("@")
            profile_url = f"https://www.instagram.com/{handle}/"
            logger.info("Falling back to ADB deep-link for creator profile: %s", profile_url)
            if self._adb_open_url(profile_url):
                if self.wait_for_profile_surface(expected_handle, timeout_seconds=8.0):
                    return True

        return False

    def open_creator_profile_direct(self, expected_handle: str) -> bool:
        handle = (expected_handle or "").strip().lstrip("@")
        if not handle:
            return False
        if self.is_profile_surface() and self.surface_mentions_creator(handle):
            return True
        profile_url = f"https://www.instagram.com/{handle}/"
        logger.info("Opening creator profile directly via ADB deep-link: %s", profile_url)
        if not self._adb_open_url(profile_url):
            return False
        time.sleep(1.8)
        return self.wait_for_profile_surface(handle, timeout_seconds=8.0)

    def wait_for_profile_surface(self, expected_handle: str, timeout_seconds: float = 6.0) -> bool:
        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            if self.is_profile_surface() and self.surface_mentions_creator(expected_handle):
                return True
            time.sleep(0.6)
        return False

    def wait_for_reel_surface(self, timeout_seconds: float = 6.0) -> bool:
        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            if self.is_reel_surface():
                return True
            time.sleep(0.6)
        return False

    def return_to_reel_surface(self, timeout_seconds: float = 8.0, max_back_presses: int = 3) -> bool:
        if self.is_reel_surface():
            return True
        deadline = time.time() + timeout_seconds
        for _ in range(max_back_presses):
            self.close_comment_sheet()
            if self.is_reel_surface():
                return True
            self.press_back()
            if self.wait_for_reel_surface(min(3.0, max(0.5, deadline - time.time()))):
                return True
            if time.time() >= deadline:
                break
        return self.is_reel_surface()

    def follow_creator_from_profile(self) -> str:
        if not self.is_profile_surface():
            return "not-on-profile"
        follow_labels = {"follow", "follow back"}
        already_labels = {"following", "requested"}

        for el in self._find_all_id(PROFILE_FOLLOW_IDS):
            label = self._element_label(el).strip().lower()
            if label in follow_labels:
                try:
                    el.click()
                    return "followed"
                except Exception:
                    continue
            if label in already_labels:
                return "already-following"

        for node in self._adb_query_nodes(PROFILE_FOLLOW_IDS, clickable_only=True):
            label = self._adb_label(node).strip().lower()
            if label in follow_labels and self._adb_tap_node(node):
                return "followed"
            if label in already_labels:
                return "already-following"

        loose_follow = self._adb_query_nodes(
            None,
            text_terms=["Follow", "Follow back", "Following", "Requested"],
            content_desc_terms=["Follow", "Follow back", "Following", "Requested"],
            clickable_only=False,
        )
        for node in loose_follow:
            label = self._adb_label(node).strip().lower()
            if label in follow_labels and self._adb_tap_node(node):
                return "followed"
            if label in already_labels:
                return "already-following"
        return "not-found"

    def thread_matches_creator(self, expected_handle: str, expected_display_name: str | None = None) -> bool:
        if not self.is_direct_thread_surface():
            return False
        source = self.dump_page_source().lower()
        expected_handle = expected_handle.lower().lstrip("@")
        if expected_handle and expected_handle in source:
            return True
        if expected_display_name and expected_display_name.lower() in source:
            return True
        return False

    def wait_for_direct_thread(
        self,
        expected_handle: str,
        expected_display_name: str | None = None,
        timeout_seconds: float = 8.0,
    ) -> bool:
        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            if self.thread_matches_creator(expected_handle, expected_display_name):
                return True
            time.sleep(0.6)
        return False

    def wait_for_thread_or_request_surface(self, timeout_seconds: float = 8.0) -> bool:
        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            if (
                self._adb_has_any_id(THREAD_SURFACE_IDS)
                or self._adb_has_any_id(THREAD_COMPOSER_IDS)
                or self._adb_has_any_id(THREAD_MESSAGE_TEXT_IDS)
                or self._adb_has_any_id(MESSAGE_REQUEST_TITLE_IDS)
                or self._adb_has_any_id(MESSAGE_REQUEST_ACCEPT_IDS)
            ):
                return True
            if self.is_direct_thread_surface() or self.is_message_request_surface():
                return True
            time.sleep(0.6)
        return (
            self._adb_has_any_id(THREAD_SURFACE_IDS)
            or self._adb_has_any_id(THREAD_COMPOSER_IDS)
            or self._adb_has_any_id(THREAD_MESSAGE_TEXT_IDS)
            or self._adb_has_any_id(MESSAGE_REQUEST_TITLE_IDS)
            or self._adb_has_any_id(MESSAGE_REQUEST_ACCEPT_IDS)
            or self.is_direct_thread_surface()
            or self.is_message_request_surface()
        )

    def wait_for_profile_message_button(self, timeout_seconds: float = 6.0) -> bool:
        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            nodes = self._adb_query_nodes(
                ["com.instagram.android:id/button_container"],
                text_terms=["Message"],
                content_desc_terms=["Message"],
                clickable_only=True,
            )
            if nodes:
                return True
            loose_nodes = self._adb_query_nodes(
                None,
                text_terms=["Message"],
                content_desc_terms=["Message"],
                clickable_only=False,
            )
            if any(_bounds_top(node.get("bounds") or "") < 1250 for node in loose_nodes):
                return True
            time.sleep(0.6)
        return False

    def open_profile_message_thread_adb(self, attempts: int = 2) -> bool:
        for attempt in range(1, max(1, attempts) + 1):
            candidates = self._adb_query_nodes(
                ["com.instagram.android:id/button_container"],
                text_terms=["Message"],
                content_desc_terms=["Message"],
                clickable_only=True,
            )
            if not candidates:
                candidates = self._adb_query_nodes(
                    None,
                    text_terms=["Message"],
                    content_desc_terms=["Message"],
                    clickable_only=False,
                )
            candidates = [
                node for node in candidates
                if "messages" not in self._adb_label(node).lower()
                and "message requests" not in self._adb_label(node).lower()
                and _bounds_top(node.get("bounds") or "") < 1250
            ]
            candidates.sort(key=lambda node: _bounds_top(node.get("bounds") or ""))
            logger.info("Profile Message candidate count on attempt %s: %s", attempt, len(candidates))
            for node in candidates[:4]:
                center = _bounds_center(node.get("bounds") or "")
                if center:
                    logger.info(
                        "Tapping profile Message candidate '%s' at %s,%s",
                        self._adb_label(node) or "Message",
                        center[0],
                        center[1],
                    )
                if not self._adb_tap_node(node):
                    continue
                time.sleep(2.0)
                if self.wait_for_thread_or_request_surface(timeout_seconds=4.0):
                    return True
                if center:
                    for x, y in (
                        (center[0] - 18, center[1]),
                        (center[0] + 18, center[1]),
                        (center[0], center[1] - 10),
                    ):
                        self._adb_tap(x, y)
                        time.sleep(1.5)
                        if self.wait_for_thread_or_request_surface(timeout_seconds=3.0):
                            return True
            time.sleep(1.0)
        return False

    def open_dm_with_creator(
        self,
        handle: str,
        display_name: str | None = None,
        *,
        prefer_deeplink: bool = False,
    ) -> bool:
        """
        Land in an existing DM / message-request with ``handle``.

        When ``prefer_deeplink`` (hybrid after browser follow), try ``ig.me/m/{handle}`` first so we
        do not depend on profile chrome + Message row (often missing or mis-detected).
        Otherwise open profile (if needed) and use Message / coordinate fallbacks.
        """
        h = (handle or "").strip().lstrip("@")
        if not h:
            return False
        dn = (display_name or "").strip() or None
        if self.thread_matches_creator(h, dn) or self.is_message_request_surface():
            return True
        if prefer_deeplink:
            for link in (f"https://ig.me/m/{h}",):
                logger.info("Trying Instagram DM entry URL: %s", link)
                if self._adb_open_url(link):
                    time.sleep(4.0)
                    if self.wait_for_thread_or_request_surface(timeout_seconds=14.0):
                        logger.info("Opened DM surface via short link.")
                        return True
        on_profile = self.is_profile_surface() or self.wait_for_profile_message_button(4.0)
        if not on_profile:
            if self.open_creator_profile_direct(h):
                time.sleep(1.2)
                on_profile = self.is_profile_surface() or self.wait_for_profile_message_button(4.0)
        if not on_profile:
            if self.open_creator_profile_from_reel(h):
                time.sleep(1.2)
                on_profile = self.is_profile_surface() or self.wait_for_profile_message_button(4.0)
        if not on_profile:
            return False
        self.dismiss_profile_relationship_sheet()
        self.wait_for_profile_message_button(10.0)
        if self.open_direct_thread_from_profile(h, dn):
            return True
        return self.open_profile_message_thread_adb(4)

    def open_direct_thread_from_profile(
        self,
        expected_handle: str,
        expected_display_name: str | None = None,
    ) -> bool:
        if self.thread_matches_creator(expected_handle, expected_display_name) or self.is_message_request_surface():
            return True
        # Newer Instagram builds sometimes omit legacy profile header IDs while the Message
        # action row is still visible — do not hard-require ``is_profile_surface()`` here.
        if not (
            self.is_profile_surface()
            or self.wait_for_profile_message_button(4.0)
            or self.is_direct_thread_surface()
        ):
            return False

        # Strategy 1: Appium element tap on Message button
        appium_tapped = self.tap_exact_id(
            ["com.instagram.android:id/button_container"],
            content_desc="Message",
            clickable_only=True,
        )
        if not appium_tapped:
            # Try broader label match
            appium_tapped = self.tap_any(
                ["Message"],
                clickable_only=True,
                resource_id_terms=["button_container", "action_bar", "message"],
                exact_first=True,
            )
        if appium_tapped:
            time.sleep(2.0)
            if self.wait_for_thread_or_request_surface(timeout_seconds=4.0):
                return True

        if True:
            adb_message_node = self._adb_query_first_node(
                ["com.instagram.android:id/button_container"],
                text="Message",
                content_desc="Message",
                clickable_only=True,
            )
            if self._adb_tap_node(adb_message_node):
                time.sleep(2.0)
                if (
                    self._adb_has_any_id(THREAD_SURFACE_IDS)
                    or self._adb_has_any_id(THREAD_MESSAGE_TEXT_IDS)
                    or self._adb_has_any_id(MESSAGE_REQUEST_TITLE_IDS)
                    or self._adb_has_any_id(MESSAGE_REQUEST_ACCEPT_IDS)
                    or self.wait_for_thread_or_request_surface(timeout_seconds=4.0)
                ):
                    return True

        if True:
            # Strategy 2: ADB tap on the Message button area (profile action bar).
            # On followed Instagram profiles the Message button sits above the
            # story highlights row, around one-third down the screen.
            width, height = self._window_size()
            msg_tap_points = [
                (int(width * 0.66), int(height * 0.34)),
                (int(width * 0.74), int(height * 0.34)),
                (int(width * 0.58), int(height * 0.34)),
                (int(width * 0.66), int(height * 0.37)),
            ]
            for x, y in msg_tap_points:
                self._adb_tap(x, y)
                time.sleep(2.0)
                if (
                    self._adb_has_any_id(THREAD_SURFACE_IDS)
                    or self._adb_has_any_id(THREAD_MESSAGE_TEXT_IDS)
                    or self._adb_has_any_id(MESSAGE_REQUEST_TITLE_IDS)
                    or self._adb_has_any_id(MESSAGE_REQUEST_ACCEPT_IDS)
                    or self.wait_for_thread_or_request_surface(timeout_seconds=4.0)
                ):
                    return True

        return self.wait_for_thread_or_request_surface(timeout_seconds=8.0)

    def harvest_direct_thread(self, *, latest_turn_slop_px: int = 64) -> dict[str, Any]:
        nodes = self.current_nodes()
        header_title = ""
        header_subtitle = ""
        recent_items: list[tuple[int, str]] = []
        cta_rows: list[tuple[int, str]] = []
        links: list[str] = []

        for node in nodes:
            rid = node["resource_id"]
            text = node["text"]
            desc = node["content_desc"]
            top = _bounds_top(node["bounds"])
            content = text or desc

            if rid in THREAD_HEADER_TITLE_IDS and text:
                header_title = text
            elif rid in THREAD_HEADER_SUBTITLE_IDS and content:
                header_subtitle = content
            elif rid in THREAD_MESSAGE_TEXT_IDS and text:
                recent_items.append((top, f"Message: {text}"))
                links.extend(_extract_links_from_texts([text]))
                links.extend(_extract_bare_external_urls_from_texts([text]))
            elif rid in THREAD_ACTION_LOG_IDS and text:
                recent_items.append((top, f"Action: {text}"))
            elif rid in THREAD_CARD_TEXT_IDS and text:
                recent_items.append((top, f"Card: {text}"))
            elif rid in THREAD_CTA_IDS:
                label = content or "CTA"
                cta_rows.append((top, label))
                recent_items.append((top, f"CTA Button: {label}"))

            for candidate in (text, desc):
                if candidate and candidate.startswith("http"):
                    links.append(candidate)

        anchor = _dm_latest_content_anchor_top(nodes)
        if anchor is not None:
            cta_cutoff = anchor - max(0, int(latest_turn_slop_px))
        elif cta_rows:
            cta_cutoff = max(y for y, _ in cta_rows) - 24
        else:
            cta_cutoff = None

        if cta_cutoff is not None:
            recent_items = [
                (y, line)
                for y, line in recent_items
                if not line.startswith("CTA Button:") or y >= cta_cutoff
            ]
            cta_labels = [lab for y, lab in cta_rows if y >= cta_cutoff]
        else:
            cta_labels = [lab for _, lab in cta_rows]

        sorted_items = sorted(recent_items, key=lambda pair: pair[0])
        recent_lines = [item for _, item in sorted_items[-10:]]

        # Build links from only the most recent 3 messages (bottom of thread).
        # These are the bot's latest replies and are the only messages that can
        # contain the final external URL.  Keeping this separate from `links`
        # (which spans the entire visible thread) prevents old reel / profile
        # URLs from polluting the Phase-3 candidate list.
        latest_msg_links: list[str] = []
        for _, line in sorted_items[-3:]:
            if not line.startswith(("Message:", "Card:")):
                continue
            text_part = line.split(":", 1)[1].strip() if ":" in line else line
            latest_msg_links.extend(_extract_links_from_texts([text_part]))
            latest_msg_links.extend(_extract_bare_external_urls_from_texts([text_part]))

        return {
            "header_title": header_title,
            "header_subtitle": header_subtitle,
            "recent_lines": recent_lines,
            "links": _dedupe_keep_order(links),
            "latest_message_links": _dedupe_keep_order(latest_msg_links),
            "cta_labels": _dedupe_keep_order(cta_labels),
            "reply_chips": [],
        }

    def wait_for_direct_thread_payload(
        self, timeout_seconds: float = 12.0, *, latest_turn_slop_px: int = 64
    ) -> dict[str, Any]:
        deadline = time.time() + timeout_seconds
        latest = self.harvest_direct_thread(latest_turn_slop_px=latest_turn_slop_px)
        while time.time() < deadline:
            latest = self.harvest_direct_thread(latest_turn_slop_px=latest_turn_slop_px)
            if latest["recent_lines"] or latest["links"] or latest["cta_labels"]:
                return latest
            time.sleep(1.0)
        return latest

    def tap_thread_cta_buttons(
        self,
        max_taps: int = 2,
        skip_labels: set[str] | None = None,
        *,
        latest_turn_slop_px: int = 64,
    ) -> list[str]:
        skip_labels = {label.lower() for label in (skip_labels or set())}

        def _label_bonus(low: str) -> int:
            score = 0
            for token in (
                "send",
                "link",
                "go",
                "get",
                "free",
                "guide",
                "download",
                "claim",
                "access",
                "tap",
                "click",
                "try",
                "accept",
            ):
                if token in low:
                    score += 4
            return min(score, 24)

        def _appium_sort_key(item: tuple[int, str, Any]) -> tuple[int, int]:
            y, label, _el = item
            low = label.lower().strip()
            if any(skip in low for skip in THREAD_CTA_NAV_SKIP_SUBSTRINGS):
                return (-1000, y)
            return (100 + _label_bonus(low), y)

        appium_rows: list[tuple[int, str, Any]] = []
        for el in self._find_all_id("com.instagram.android:id/cta_button"):
            label = self._element_label(el) or "CTA"
            low_l = label.lower().strip()
            if low_l in skip_labels:
                continue
            if any(skip in low_l for skip in THREAD_CTA_NAV_SKIP_SUBSTRINGS):
                continue
            try:
                y = int((el.location or {}).get("y", 0))
            except Exception:
                y = 0
            appium_rows.append((y, label, el))
        nodes_snap = self.current_nodes()
        filtered_appium = _filter_y_latest_turn_only(
            appium_rows, nodes_snap, slop_px=latest_turn_slop_px
        )
        appium_cta_by_label: dict[str, tuple[int, str, Any]] = {}
        for y, label, el in filtered_appium:
            low_l = label.lower().strip()
            prev = appium_cta_by_label.get(low_l)
            if not prev or y > prev[0]:
                appium_cta_by_label[low_l] = (y, label, el)
        candidates = list(appium_cta_by_label.values())

        tapped: list[str] = []
        for _, label, el in sorted(candidates, key=_appium_sort_key, reverse=True):
            try:
                el.click()
                tapped.append(label)
                time.sleep(1.5)
            except Exception:
                continue
            if len(tapped) >= max_taps:
                break
            if self.is_external_link_confirm_surface() or self.is_in_app_browser_surface():
                break
        if tapped:
            return tapped

        def _adb_sort_key(entry: tuple[int, str, dict[str, str]]) -> tuple[int, int]:
            y, label, node = entry
            rid = node.get("resource_id") or ""
            low = label.lower().strip()
            if low in skip_labels:
                return (-2000, y)
            if any(skip in low for skip in THREAD_CTA_NAV_SKIP_SUBSTRINGS):
                return (-1000, y)
            tier = 200 if rid in THREAD_CTA_IDS else 50 + _label_bonus(low)
            return (tier, y)

        adb_cta_rows: list[tuple[int, str, dict[str, str]]] = []
        adb_other_rows: list[tuple[int, str, dict[str, str]]] = []
        seen_adb: set[tuple[str, int]] = set()
        for node in self.current_nodes():
            rid = node.get("resource_id") or ""
            label = self._adb_label(node) or "CTA"
            low = label.lower()
            y = _bounds_top(node.get("bounds") or "")
            clickable = (node.get("clickable") or "").lower() == "true"
            if not clickable:
                continue
            if any(skip in low for skip in THREAD_CTA_NAV_SKIP_SUBSTRINGS):
                continue
            # Only `cta_button` rows or clear DM verbs — never generic "open" (story rows).
            if rid not in THREAD_CTA_IDS and not any(
                token in low
                for token in (
                    "send",
                    "link",
                    "click",
                    "tap",
                    "download",
                    "claim",
                    "access",
                    "get",
                    "go",
                    "free",
                )
            ):
                continue
            if low in skip_labels:
                continue
            entry = (y, label, node)
            if rid in THREAD_CTA_IDS:
                adb_cta_rows.append(entry)
                continue
            key = (low, y)
            if key in seen_adb:
                continue
            seen_adb.add(key)
            adb_other_rows.append(entry)

        adb_pre = adb_cta_rows + adb_other_rows
        nodes_adb = self.current_nodes()
        adb_filtered = _filter_y_latest_turn_only(
            adb_pre, nodes_adb, slop_px=latest_turn_slop_px
        )
        # Re-split filtered rows: `cta_button` id vs verb-matched generic rows
        cta_by_label_dict: dict[str, tuple[int, str, dict[str, str]]] = {}
        adb_rest: list[tuple[int, str, dict[str, str]]] = []
        for y, label, node in adb_filtered:
            rid = node.get("resource_id") or ""
            low = label.lower()
            if rid in THREAD_CTA_IDS:
                prev = cta_by_label_dict.get(low)
                if not prev or y > prev[0]:
                    cta_by_label_dict[low] = (y, label, node)
            else:
                adb_rest.append((y, label, node))
        adb_candidates = list(cta_by_label_dict.values()) + adb_rest
        for _, label, node in sorted(adb_candidates, key=_adb_sort_key, reverse=True):
            if not self._adb_tap_node(node):
                continue
            tapped.append(label)
            time.sleep(1.5)
            if len(tapped) >= max_taps:
                break
            if self.is_external_link_confirm_surface() or self.is_in_app_browser_surface():
                break
        return tapped

    def confirm_external_link_sheet(self) -> bool:
        if not self.is_external_link_confirm_surface():
            return False
        for label in ("Open link", "Open Link", "Visit website", "Visit site", "Continue"):
            if self.tap_exact_id(
                EXTERNAL_CONFIRM_PRIMARY_IDS,
                content_desc=label,
                clickable_only=True,
            ):
                return True
            if self.tap_exact_id(EXTERNAL_CONFIRM_PRIMARY_IDS, text=label, clickable_only=True):
                return True
            if self.tap_any([label], clickable_only=True, exact_first=True):
                return True
        if self.tap_exact_id(
            EXTERNAL_CONFIRM_PRIMARY_IDS,
            content_desc="Continue",
            clickable_only=True,
        ):
            return True
        if self.tap_exact_id(EXTERNAL_CONFIRM_PRIMARY_IDS, text="Continue", clickable_only=True):
            return True
        if self.tap_any(["Continue"], clickable_only=True, exact_first=False):
            return True
        node = self._adb_query_first_node(
            EXTERNAL_CONFIRM_PRIMARY_IDS,
            text="Continue",
            content_desc="Continue",
            clickable_only=True,
        )
        if node and self._adb_tap_node(node):
            return True
        for node2 in self.current_nodes():
            if (node2.get("clickable") or "").lower() != "true":
                continue
            blob = (self._adb_label(node2) or "").lower()
            if "continue" in blob:
                if self._adb_tap_node(node2):
                    return True
        return False

    def _has_instagram_browser_address_url(self) -> bool:
        """True when IG shows an http(s) URL in the in-app browser chrome (address bar / subtitle)."""
        if (self.current_package() or "") != self.package_name:
            return False
        u = (self.read_browser_url() or "").strip()
        return u.startswith("http://") or u.startswith("https://")

    def open_in_app_browser_menu(self) -> bool:
        if not (self.is_in_app_browser_surface() or self._has_instagram_browser_address_url()):
            return False
        if self.tap_exact_id(IN_APP_BROWSER_MENU_BUTTON_IDS, clickable_only=True):
            return True
        for rid in IN_APP_BROWSER_MENU_BUTTON_IDS:
            node = self._adb_query_first_node([rid], clickable_only=True)
            if node and self._adb_tap_node(node):
                return True
        return False

    def _pick_external_url_from_clipboard_text(self) -> str | None:
        """Parse clipboard; prefer normalized external URLs that include path and/or query."""
        text = ""
        if self.driver:
            try:
                text = str(self.driver.get_clipboard_text() or "").strip()
            except Exception:
                pass
        if not text:
            text = self._adb_get_clipboard_text()
        text = (text or "").strip()
        candidates: list[str] = []
        if _looks_like_url(text):
            candidates.append(text)
        for m in re.finditer(r"https?://[^\s<>\")']+", text):
            candidates.append(m.group(0).rstrip(".,);\"'"))
        normed: list[str] = []
        for c in candidates:
            n = _normalize_external_http_url(c.strip())
            if n and n not in normed:
                normed.append(n)
        for n in normed:
            if _external_http_url_has_routing(n):
                return n
        return normed[0] if normed else None

    def _trusted_full_url_from_chrome_subtitle(self) -> str | None:
        """IG subtitle / URL bar often shows only ``domain.tld`` — ignore unless path or query exists."""
        direct = (self.read_browser_url() or "").strip()
        if not direct or not _looks_like_url(direct):
            return None
        norm = _normalize_external_http_url(direct)
        if norm and _external_http_url_has_routing(norm):
            return norm
        return None

    def _tap_instagram_overflow_copy_link_row(self) -> bool:
        """
        Tap **Copy link** in the ⋮ overflow. The row TextView is often not ``clickable=true``;
        coordinates still hit the list row on IG builds.
        """
        if self.driver:
            try:
                el = self._query_first(
                    ["Copy link", "Copy Link"],
                    clickable_only=False,
                    exact_first=False,
                )
                if el:
                    el.click()
                    time.sleep(0.35)
                    return True
            except Exception:
                pass
            for rid in IN_APP_BROWSER_MENU_ITEM_IDS:
                try:
                    el = self._query_first_id(
                        [rid],
                        text="Copy link",
                        content_desc=None,
                        clickable_only=False,
                    )
                    if el:
                        el.click()
                        time.sleep(0.35)
                        return True
                except Exception:
                    continue
            try:
                if self.tap_any(["Copy link", "Copy Link"], clickable_only=False, exact_first=False):
                    time.sleep(0.35)
                    return True
            except Exception:
                pass

        candidates = self._adb_query_nodes(
            None,
            text_terms=["copy link"],
            clickable_only=False,
        )

        def _row_score(node: dict[str, str]) -> tuple[int, int, int]:
            t = (node.get("text") or "").strip()
            d = (node.get("content_desc") or "").strip()
            blob = (t + " " + d).strip().lower()
            exact = 1 if blob == "copy link" or t.lower() == "copy link" else 0
            click = 1 if (node.get("clickable") or "").lower() == "true" else 0
            y = _bounds_top(node.get("bounds") or "")
            return (exact, click, y)

        candidates.sort(key=_row_score, reverse=True)
        for n in candidates:
            if self._adb_tap_node(n):
                return True

        for label in ("Copy link", "Copy Link"):
            n = self._adb_query_first_node(
                IN_APP_BROWSER_MENU_ITEM_IDS,
                text=label,
                content_desc=label,
                clickable_only=False,
            )
            if n and self._adb_tap_node(n):
                return True
        return False

    def _extract_url_from_browser_intent(self) -> str | None:
        """Parse the in-app browser's intent URL from `dumpsys activity activities`."""
        if not self.adb_path:
            return None
        code, stdout, _ = self._adb_shell(
            "dumpsys", "activity", "activities", timeout=8.0,
        )
        if code != 0 or not stdout:
            return None
        for match in re.finditer(
            r"BrowserLite.*?dat=(https?://[^\s}]+)", stdout, re.DOTALL
        ):
            raw = match.group(1).strip()
            # Instagram wraps external URLs through l.instagram.com/?u=<encoded>
            u_match = re.search(r"[?&]u=([^&\s]+)", raw)
            if u_match:
                from urllib.parse import unquote
                decoded = unquote(u_match.group(1))
                if _looks_like_url(decoded):
                    norm = _normalize_external_http_url(decoded)
                    if norm:
                        return norm
            norm = _normalize_external_http_url(raw)
            if norm:
                return norm
        return None

    def _extract_url_from_webview_content(self) -> str | None:
        """Scan visible text nodes in the WebView for http(s) URLs."""
        texts = self.visible_texts()
        links = _extract_links_from_texts(texts)
        for link in links:
            norm = _normalize_external_http_url(link)
            if norm:
                return norm
        bare = _extract_bare_external_urls_from_texts(texts)
        if bare:
            return bare[0]
        return None

    def copy_in_app_browser_link(self) -> tuple[str | None, bool]:
        """
        Returns (url, got_url).

        Tries ⋮→Copy link (clipboard) up to two passes (re-open overflow if needed).
        Falls back to address bar, intent URL from dumpsys, then visible WebView text.
        """
        if not (self.is_in_app_browser_surface() or self._has_instagram_browser_address_url()):
            return (None, False)

        bar_url = (self.read_browser_url() or "").strip()
        bar_url = bar_url if _looks_like_url(bar_url) else None

        menu_ok = self.open_in_app_browser_menu()
        if not menu_ok:
            for rid in IN_APP_BROWSER_MENU_BUTTON_IDS:
                node = self._adb_query_first_node([rid], clickable_only=True)
                if node and self._adb_tap_node(node):
                    menu_ok = True
                    time.sleep(1.0)
                    break
        if not menu_ok:
            intent_url = self._extract_url_from_browser_intent()
            return (intent_url or bar_url, bool(intent_url or bar_url))

        time.sleep(1.0)
        picked: str | None = None
        for copy_try in range(2):
            if self._tap_instagram_overflow_copy_link_row():
                time.sleep(1.0 if copy_try else 0.9)
                picked = self._pick_external_url_from_clipboard_text()
                if picked:
                    return (picked, True)
            try:
                self.press_back()
            except Exception:
                pass
            time.sleep(0.5)
            if copy_try == 0 and self.open_in_app_browser_menu():
                time.sleep(0.75)
                continue
            break

        try:
            self.press_back()
        except Exception:
            pass

        # Clipboard failed — try intent URL (most reliable on emulators where
        # `adb shell cmd clipboard` is unsupported).
        intent_url = self._extract_url_from_browser_intent()
        if intent_url:
            logger.info("Clipboard unavailable; extracted URL from browser intent: %s", intent_url)
            return (intent_url, True)

        # Last resort: scan WebView content for links.
        wv_url = self._extract_url_from_webview_content()
        if wv_url:
            logger.info("Clipboard unavailable; extracted URL from WebView content: %s", wv_url)
            return (wv_url, True)

        return (bar_url, bool(bar_url))

    def return_to_dm_thread_from_handoff(self, expected_handle: str, max_back_presses: int = 14) -> bool:
        """After an in-app / external sheet handoff, press back until the DM thread is visible again."""
        handle = (expected_handle or "").strip().lstrip("@").lower()
        for _ in range(max(1, max_back_presses)):
            if self.is_direct_thread_surface():
                if not handle:
                    return True
                if self.thread_matches_creator(handle, None):
                    return True
            self.press_back()
            time.sleep(0.75)
        return self.is_direct_thread_surface() and (
            not handle or self.thread_matches_creator(handle, None)
        )

    def leave_in_app_browser_for_phase_handoff(self, creator_handle: str = "", max_back_steps: int = 16) -> None:
        """
        After ⋮→Copy link, exit the in-app WebView so the native leg finishes on DM/home
        instead of idling inside the browser chrome while Phase 3 runs on desktop.
        """
        if not (
            self.is_in_app_browser_surface()
            or self._has_instagram_browser_address_url()
        ):
            return
        for rid in IN_APP_BROWSER_CLOSE_IDS:
            node = self._adb_query_first_node([rid], clickable_only=True)
            if node and self._adb_tap_node(node):
                time.sleep(1.0)
                break
        steps = 0
        while steps < max_back_steps and (
            self.is_in_app_browser_surface() or self._has_instagram_browser_address_url()
        ):
            self.press_back()
            time.sleep(0.55)
            steps += 1
        ch = (creator_handle or "").strip().lstrip("@")
        if ch and not self.is_direct_thread_surface():
            self.return_to_dm_thread_from_handoff(ch)

    def wait_for_cta_handoff(self, timeout_seconds: float = 15.0) -> dict[str, Any] | None:
        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            if self.is_external_link_confirm_surface():
                if self.confirm_external_link_sheet():
                    time.sleep(2.5)
                    continue

            if self.is_in_app_browser_surface() or self._has_instagram_browser_address_url():
                snapshot = self.capture_surface_snapshot("instagram-in-app-browser")
                snapshot["surface"] = "instagram_in_app_browser"
                copied_url, clipboard_trusted = self.copy_in_app_browser_link()
                if copied_url:
                    snapshot["url"] = copied_url
                    snapshot["links"] = prioritize_native_followup_links(
                        [copied_url, *snapshot.get("links", [])]
                    )
                else:
                    # copy_in_app_browser_link already tried clipboard, intent,
                    # WebView, and bar URL.  Last resort: infer from domain subtitle.
                    domain = self.in_app_browser_domain()
                    if domain:
                        inferred = f"https://{domain}"
                        snapshot["url"] = inferred
                        snapshot["links"] = prioritize_native_followup_links(
                            [inferred, *snapshot.get("links", [])]
                        )
                return snapshot

            snapshot = self.detect_external_handoff()
            if snapshot:
                return snapshot
            time.sleep(1.0)
        return None

    def wait_for_dm_surface(self, preferred_terms: list[str], timeout_seconds: float = 8.0) -> bool:
        hints = _dedupe_keep_order([*THREAD_SURFACE_HINTS, *DEFAULT_QUICK_REPLIES])
        return self.wait_for_any_visible_text(hints, timeout_seconds=timeout_seconds)

    def open_recent_thread(self, preferred_terms: list[str], max_scrolls: int = 4) -> bool:
        preferred_terms = [term for term in preferred_terms if term]
        generic_skip = ("note", "search", "camera", "new message", "message requests")

        for _ in range(max_scrolls + 1):
            if preferred_terms and self.tap_any(preferred_terms, clickable_only=True):
                time.sleep(1.5)
                if self.wait_for_dm_surface(preferred_terms, timeout_seconds=4):
                    return True
                self.press_back()
                time.sleep(1.0)

            candidates = self._candidate_elements()
            scored: list[tuple[int, str, Any]] = []
            for el in candidates[:24]:
                blob = self._element_blob(el)
                low = blob.lower()
                if len(low) < 2 or any(skip in low for skip in generic_skip):
                    continue
                score = 0
                for term in preferred_terms:
                    t = term.lower()
                    if t in low:
                        score += len(t) + 5
                if "unread" in low or "new messages" in low:
                    score += 8
                if "attachment" in low:
                    score += 4
                if score > 0 or len(scored) < 6:
                    scored.append((score, blob, el))

            scored.sort(key=lambda item: item[0], reverse=True)
            for _, _, el in scored[:6]:
                try:
                    el.click()
                    time.sleep(1.5)
                    if self.wait_for_dm_surface(preferred_terms, timeout_seconds=4):
                        return True
                    self.press_back()
                    time.sleep(1.0)
                except Exception:
                    continue

            self.swipe_vertical("up", times=1)
        return False

    def tap_quick_reply_buttons(
        self,
        labels: list[str],
        max_taps: int = 2,
        *,
        latest_turn_slop_px: int = 64,
    ) -> list[str]:
        tapped: list[str] = []
        seen: set[str] = set()
        labels_clean = [label.strip() for label in labels if label and label.strip()]
        base_conditions = ['@clickable="true"']

        appium_rows: list[tuple[int, str, Any]] = []
        if self.driver and self.AppiumBy:
            seen_el_ids: set[int] = set()
            for label in labels_clean:
                literal = _xpath_literal(label)
                conditions = [*base_conditions, f"(@text={literal} or @content-desc={literal})"]
                xpath = "//*[" + " and ".join(conditions) + "]"
                for el in self._find_all_xpath(xpath):
                    eid = id(el)
                    if eid in seen_el_ids:
                        continue
                    seen_el_ids.add(eid)
                    try:
                        y = int((el.location or {}).get("y", 0))
                    except Exception:
                        y = 0
                    blob = self._element_blob(el) or label
                    appium_rows.append((y, blob, el))
            if not appium_rows:
                for label in labels_clean:
                    expr = (
                        _contains_ci("@text", label)
                        + " or "
                        + _contains_ci("@content-desc", label)
                        + " or "
                        + _contains_ci("@resource-id", label)
                    )
                    conditions = [*base_conditions, f"({expr})"]
                    xpath = "//*[" + " and ".join(conditions) + "]"
                    for el in self._find_all_xpath(xpath):
                        eid = id(el)
                        if eid in seen_el_ids:
                            continue
                        seen_el_ids.add(eid)
                        try:
                            y = int((el.location or {}).get("y", 0))
                        except Exception:
                            y = 0
                        blob = self._element_blob(el) or label
                        appium_rows.append((y, blob, el))

        if appium_rows:
            nodes_snap = self.current_nodes()
            filtered = _filter_y_latest_turn_only(
                appium_rows, nodes_snap, slop_px=latest_turn_slop_px
            )
            filtered.sort(key=lambda row: row[0], reverse=True)
            for _y, blob, el in filtered:
                if len(tapped) >= max_taps:
                    break
                norm = (blob or "").lower()
                if norm in seen:
                    continue
                seen.add(norm)
                try:
                    el.click()
                    tapped.append(blob)
                    time.sleep(2)
                except Exception:
                    break
            if tapped:
                return tapped

        label_terms = list(labels_clean)
        term_lows = [t.lower() for t in label_terms]
        adb_rows: list[tuple[int, str, dict[str, str]]] = []
        for node in self.current_nodes():
            if (node.get("clickable") or "").lower() != "true":
                continue
            rid = node.get("resource_id") or ""
            if rid in THREAD_CTA_IDS:
                continue
            if "composer" in rid.lower() or "edittext" in rid.lower():
                continue
            label = (node.get("text") or "").strip()
            desc = (node.get("content_desc") or "").strip()
            label_l = label.lower()
            desc_l = desc.lower()
            hit_display: str | None = None
            for term in term_lows:
                if not term:
                    continue
                if term == label_l or term == desc_l:
                    hit_display = label or desc or term
                    break
                if len(term) >= 12 and (term in label_l or term in desc_l):
                    hit_display = label or desc or term
                    break
            if not hit_display:
                continue
            y = _bounds_top(node.get("bounds") or "")
            adb_rows.append((y, hit_display, node))

        if adb_rows:
            nodes_adb = self.current_nodes()
            adb_filtered = _filter_y_latest_turn_only(
                adb_rows, nodes_adb, slop_px=latest_turn_slop_px
            )
            adb_filtered.sort(key=lambda row: row[0], reverse=True)
            adb_seen: set[str] = set()
            for _y, hit_display, node in adb_filtered:
                if len(tapped) >= max_taps:
                    break
                norm = hit_display.lower()
                if norm in adb_seen:
                    continue
                adb_seen.add(norm)
                if not self._adb_tap_node(node):
                    continue
                tapped.append(hit_display)
                time.sleep(2.0)
        return tapped

    def read_browser_url(self) -> str | None:
        if self.driver:
            for resource_id in BROWSER_URL_RESOURCE_IDS:
                for el in self._find_all_id(resource_id):
                    text = (el.text or el.get_attribute("text") or "").strip()
                    if text:
                        return text
            generic = self._find_all_xpath(
                f'//*[{_contains_ci("@resource-id", "url")} or {_contains_ci("@resource-id", "address")}]'
            )
            for el in generic[:6]:
                text = self._element_blob(el)
                if text:
                    return text
        for node in self.current_nodes():
            rid = (node.get("resource_id") or "").lower()
            if not any(
                token in rid
                for token in (
                    "url_bar",
                    "mozac_browser_toolbar_url",
                    "address",
                    "ig_browser_text_subtitle",
                )
            ):
                continue
            for key in ("text", "content_desc"):
                t = (node.get(key) or "").strip()
                if t and (t.startswith("http") or "://" in t or "." in t):
                    return t
        return None

    def detect_external_handoff(self) -> dict[str, Any] | None:
        if self.is_external_link_confirm_surface():
            return None
        package = self.current_package()
        activity = self.current_activity()

        # Still on a DM thread or message-request surface inside Instagram — not a handoff.
        if (package or "") == self.package_name and (
            self.is_direct_thread_surface() or self.is_message_request_surface()
        ):
            return None

        url = self.read_browser_url()
        texts = self.visible_texts()
        links = _dedupe_keep_order([*([url] if _looks_like_url(url or "") else []), *_extract_links_from_texts(texts)])
        if (package or "") == self.package_name:
            links = prioritize_native_followup_links(links)

        if self.is_in_app_browser_surface():
            snapshot = self.capture_surface_snapshot("instagram-in-app-browser")
            snapshot["surface"] = "instagram_in_app_browser"
            domain = self.in_app_browser_domain()
            if domain:
                snapshot["domain"] = domain
            merged = _dedupe_keep_order([*links, *snapshot.get("links", [])])
            snapshot["links"] = prioritize_native_followup_links(merged)
            snapshot["url"] = snapshot["links"][0] if snapshot["links"] else url
            return snapshot

        if package and package != self.package_name:
            snapshot = self.capture_surface_snapshot("external-handoff")
            snapshot["url"] = url
            snapshot["links"] = _dedupe_keep_order([*links, *snapshot.get("links", [])])
            return snapshot

        if url or (links and not self.is_direct_thread_surface()):
            snapshot = self.capture_surface_snapshot("inline-link-surface")
            snapshot["url"] = url
            snapshot["links"] = _dedupe_keep_order([*links, *snapshot.get("links", [])])
            if (package or "") == self.package_name:
                snapshot["links"] = prioritize_native_followup_links(snapshot["links"])
                if snapshot["links"]:
                    snapshot["url"] = snapshot["links"][0]
            return snapshot
        return None


class InstagramNativeAgent:
    """
    Native Instagram extractor that uses Android Emulator + Appium.

    The current web pipeline remains unchanged. This class is only used by the
    new native-app endpoints and CLI command.
    """

    def __init__(self, config: dict[str, Any]):
        self.config = config
        self.native = _native_config(config)

    async def get_status(self) -> InstagramNativeStackStatus:
        return inspect_instagram_native_stack(self.config)

    async def extract(self, reel_url: str) -> RawContent | None:
        from nemoclaw.agents.reels import _direct_extract_caption, hybrid_native_browser_reel_session
        from nemoclaw.instagram_patterns import detect_gated_pattern

        status = inspect_instagram_native_stack(self.config)
        if not status.ready:
            raise RuntimeError("Instagram native stack is not ready: " + " ".join(status.issues))

        ghost = self.config.get("instagram_ghost", {}) or {}
        default_keyword = (self.native.get("default_keyword") or "GUIDE").strip()
        gu, gp = ghost.get("username"), ghost.get("password")
        hybrid = bool(self.native.get("hybrid_browser_engage", True))
        browser_prerun = hybrid and bool(gu and gp)
        always_engage = bool(ghost.get("always_engage"))
        ghost_default_kw = (ghost.get("default_keyword") or "").strip()

        browser_result: dict[str, Any] = {"login_ok": False, "follow_ok": False, "comment_ok": False}

        if browser_prerun:
            dwell = max(0.0, float(self.native.get("hybrid_browser_dwell_seconds", 6)))
            reel_settle = max(3.0, float(self.native.get("hybrid_reel_settle_seconds", 8)))
            creator_hint = _extract_handle_from_url(reel_url)
            preflight, browser_result = await hybrid_native_browser_reel_session(
                reel_url,
                str(gu),
                str(gp),
                creator_hint,
                default_keyword=default_keyword,
                always_engage=always_engage,
                ghost_default_keyword=ghost_default_kw or None,
                dwell_after_comment_seconds=dwell,
                reel_settle_seconds=reel_settle,
                uppercase_fallback_keyword=bool(
                    self.native.get("uppercase_fallback_comment_keyword", False)
                ),
            )
            caption_text = (preflight.text if preflight else "") or ""
            gated_type = browser_result.get("gated_type")
            keyword = browser_result.get("pattern_keyword")
            engage_keyword = (browser_result.get("engage_keyword") or "").strip() or _sanitize_comment_keyword(
                keyword or default_keyword, default_keyword
            )
            # Authoritative: resolved in the same Playwright session (reel poster, never the ghost viewer).
            creator = (browser_result.get("creator_handle") or "").strip().lstrip("@")
            if not creator:
                creator = (
                    (preflight.creator if preflight else "")
                    or _extract_handle_from_caption_text(caption_text)
                    or _extract_handle_from_url(reel_url)
                ).strip().lstrip("@")
            ghost_h = str(gu).strip().lstrip("@").lower()
            if creator.lower() == ghost_h:
                creator = (
                    _extract_handle_from_caption_text(caption_text).strip().lstrip("@")
                    or _extract_handle_from_url(reel_url).strip().lstrip("@")
                )
            if creator.lower() == ghost_h:
                logger.warning(
                    "Native hybrid: creator handle matches ghost account after fallbacks — "
                    "using empty handle so native code can open profile from the reel chrome (tap author)."
                )
                creator = ""
        else:
            preflight = await _direct_extract_caption(reel_url)
            creator = (
                (preflight.creator if preflight else "")
                or _extract_handle_from_caption_text(preflight.text if preflight else "")
                or _extract_handle_from_url(reel_url)
            )
            caption_text = preflight.text if preflight else ""
            gated_type, keyword = detect_gated_pattern(caption_text)
            if always_engage and not gated_type:
                gated_type = "comment_keyword"
                keyword = (ghost_default_kw or default_keyword).strip()
                logger.info(
                    "instagram_ghost.always_engage=true — native hybrid will run browser follow+comment "
                    f"with keyword {keyword!r}."
                )
            engage_keyword = _sanitize_comment_keyword(keyword or default_keyword, default_keyword)

        if browser_prerun:
            logger.info(
                "Hybrid Phase 1 (browser): single Playwright session — caption on reel, then follow + comment; "
                "emulator starts only after the browser closes."
            )

        comment_stage_timeout = max(8.0, float(self.native.get("comment_stage_timeout_seconds", 20)))
        dm_wait_budget = max(2.0, float(self.native.get("dm_wait_interval_seconds", 30)))
        dm_poll_interval = max(2.0, float(self.native.get("dm_poll_interval_seconds", 5)))
        comment_retry_limit = max(1, int(self.native.get("comment_retry_limit", 2)))

        dm_text = ""
        dm_links: list[str] = []
        # Verbatim http(s) for Phase 3: in-app browser ⋮→Copy link (clipboard), handoff snapshot
        # URL, thread/system-browser fallback, or end-of-run clipboard recovery — not scraped DM text alone.
        dm_clipboard_verbatim: list[str] = []
        native_trace: list[str] = []
        handoff_notes: list[str] = []
        screenshot_paths: list[str] = []
        comment_verified = False
        follow_preflight_done = False
        should_shutdown_emulator_for_phase3 = False

        def record(message: str) -> None:
            logger.info(message)
            native_trace.append(message)

        emulator = AndroidEmulatorManager(self.config, status)
        appium = AppiumServerManager(status)

        async def _boot_stack() -> str:
            s = await emulator.ensure_device()
            await appium.ensure_running()
            return s

        if browser_prerun:
            comment_verified = bool(browser_result.get("comment_ok"))
            follow_preflight_done = bool(browser_result.get("follow_ok"))
            record(
                "Hybrid Phase 1 (browser): "
                f"login_ok={bool(browser_result.get('login_ok'))} "
                f"follow_ok={follow_preflight_done} comment_ok={comment_verified}."
            )
        serial = await _boot_stack()

        # Hybrid: reel comments are posted only in Phase 1 (Playwright). Never open the reel on
        # the emulator solely to duplicate the keyword comment — that breaks the browser-only rule.
        skip_native_reel_engagement = bool(browser_prerun)

        # Create and connect the Appium driver BEFORE opening the reel.
        # The Appium connect() call sets up UiAutomator2 instrumentation
        # which can restart Instagram's main activity if appActivity is
        # specified.  By connecting first (without appActivity) and then
        # deep-linking the reel, the reel stays in the foreground.
        controller = AndroidInstagramController(
            status.appium_server_url,
            serial,
            status.package_name,
            status.app_activity,
            adb_path=status.adb_path,
            driver_call_timeout_seconds=float(self.native.get("appium_call_timeout_seconds", 1.5)),
        )
        dm_controller = controller

        async def capture_debug_surface(label: str, reason: str) -> None:
            snapshot = await asyncio.to_thread(controller.capture_surface_snapshot, label)
            screenshot = snapshot.get("screenshot")
            if screenshot:
                screenshot_paths.append(screenshot)
            package = snapshot.get("package") or "unknown"
            activity = snapshot.get("activity") or "unknown"
            preview = "\n".join((snapshot.get("texts") or [])[:20]).strip()
            detail = [
                f"Reason: {reason}",
                f"Package: {package}",
                f"Activity: {activity}",
            ]
            if preview:
                detail.append(preview)
            handoff_notes.append(f"--- DEBUG SURFACE ({label}) ---\n" + "\n".join(detail))
            record(f"Captured debug surface '{label}' on {package} / {activity}.")

        async def _reload_reel() -> bool:
            """Re-open the reel via ADB deep link without Appium reel introspection."""
            record("Reloading reel via ADB deep link for retry...")
            ok = await asyncio.to_thread(controller._adb_open_url, reel_url)
            if not ok:
                return False
            await asyncio.sleep(float(self.native.get("post_open_wait_seconds", 8)))
            return True

        try:
            await asyncio.to_thread(controller.connect)
            record(
                f"Connected Appium UiAutomator2 on "
                f"{'emulator' if status.use_emulator else 'device'} {serial}."
            )

            if skip_native_reel_engagement:
                record(
                    "Hybrid Phase 2 (native): reel keyword comment runs only in the desktop browser — "
                    "skipping emulator reel open + native comment; opening creator profile for DM / CTA."
                )
            else:
                # Deep-link the reel — Appium is connected but has not disturbed the app.
                await emulator.open_url_in_app(serial, reel_url, status.package_name)
                record(f"Opened reel via ADB deep link: {reel_url}")
                await asyncio.sleep(float(self.native.get("post_open_wait_seconds", 8)))

                reel_ready = True
                record("Proceeding from the opened reel into native comment automation.")

                # ── Comment stage with retry (emulator-only path) ──
                if bool(self.native.get("attempt_comment", True)) and gated_type in (
                    "comment_keyword",
                    "dm_request",
                ):
                    for attempt in range(1, comment_retry_limit + 1):
                        if not reel_ready:
                            reel_ready = await asyncio.to_thread(
                                controller.wait_for_reel_surface,
                                float(self.native.get("ui_settle_timeout_seconds", 8)),
                            )
                        if not reel_ready:
                            record(
                                f"Comment attempt {attempt}/{comment_retry_limit}: "
                                "reel surface not available."
                            )
                            if attempt < comment_retry_limit:
                                reel_ready = await _reload_reel()
                            continue

                        record(
                            f"Comment attempt {attempt}/{comment_retry_limit}: "
                            f"submitting keyword '{engage_keyword}'"
                        )
                        try:
                            submitted = await asyncio.wait_for(
                                asyncio.to_thread(controller.submit_comment, engage_keyword),
                                timeout=comment_stage_timeout,
                            )
                        except asyncio.TimeoutError:
                            submitted = False
                            record(
                                f"Comment submission timed out after {int(comment_stage_timeout)}s "
                                f"on attempt {attempt}/{comment_retry_limit}."
                            )
                            await capture_debug_surface(
                                f"comment-timeout-{attempt}",
                                f"Comment submission timed out on attempt {attempt}.",
                            )
                        if submitted:
                            comment_verified = True
                            record(f"Posted native-app comment: {engage_keyword}")
                            break
                        else:
                            record(f"Comment attempt {attempt} failed.")
                            if attempt < comment_retry_limit:
                                await asyncio.to_thread(controller.close_comment_sheet)
                                reel_ready = await _reload_reel()

                    if not comment_verified:
                        record(
                            "All comment attempts exhausted; proceeding to DM stage "
                            "without verified comment."
                        )

                # Exit the keyboard / comment sheet before jumping to the creator profile.
                await asyncio.to_thread(controller.press_back)
                await asyncio.sleep(0.6)
                await asyncio.to_thread(controller.press_back)
                await asyncio.sleep(0.8)

            # ── Open creator profile / DM thread ──
            display_for_dm: str | None = None
            if browser_prerun:
                display_for_dm = (browser_result.get("creator_display_name") or "").strip() or None

            thread_opened = False
            profile_opened = False

            if skip_native_reel_engagement and creator:
                record(
                    "Hybrid Phase 2: open DM directly via https://ig.me/m/… (then profile Message if needed)."
                )
                thread_opened = await asyncio.to_thread(
                    controller.open_dm_with_creator,
                    creator,
                    display_for_dm,
                    prefer_deeplink=True,
                )
                if thread_opened:
                    profile_opened = True
                    record("Hybrid: DM thread opened without relying on profile Message row.")
                    await asyncio.sleep(2.0)

            if not thread_opened:
                record(
                    "Opening creator profile for Message → DM."
                    if skip_native_reel_engagement
                    else "Opening creator profile after the comment stage."
                )
                profile_opened = False
                if creator:
                    profile_opened = await asyncio.to_thread(controller.open_creator_profile_direct, creator)
                if not profile_opened:
                    record("Direct creator-profile open failed; trying reel/profile fallback.")
                    profile_opened = await asyncio.to_thread(controller.open_creator_profile_from_reel, creator)
                if profile_opened:
                    record("Opened creator profile in native app.")
                else:
                    record("Could not open the creator profile after comment stage; all strategies tried.")

                if profile_opened and bool(self.native.get("attempt_follow", True)) and not follow_preflight_done:
                    follow_state = await asyncio.to_thread(controller.follow_creator_from_profile)
                    if follow_state == "followed":
                        record("Tapped Follow on the creator profile.")
                        await asyncio.sleep(2.0)
                    elif follow_state == "already-following":
                        record("Creator already appears followed on the profile.")
                    elif follow_state == "not-found":
                        record("Follow button was not available on the profile.")
                    dismissed_sheet = await asyncio.to_thread(controller.dismiss_profile_relationship_sheet)
                    if dismissed_sheet:
                        record("Dismissed the profile relationship sheet before opening Message.")

                if creator:
                    thread_opened = await asyncio.to_thread(
                        controller.open_dm_with_creator,
                        creator,
                        display_for_dm,
                        prefer_deeplink=False,
                    )
                if thread_opened:
                    record("Opened creator DM surface (profile Message / Appium fallbacks).")
                    await asyncio.sleep(2.0)
                else:
                    record("Could not open a DM thread from profile / deep link.")
                    snapshot = await asyncio.to_thread(
                        dm_controller.capture_surface_snapshot, "profile-message-failed"
                    )
                    screenshot = snapshot.get("screenshot")
                    if screenshot:
                        screenshot_paths.append(screenshot)
                    handoff_notes.append(
                        "--- DEBUG SURFACE (profile-message-failed) ---\n"
                        + "\n".join(
                            [
                                "Reason: Could not open DM (ig.me + profile Message strategies).",
                                f"Package: {snapshot.get('package') or 'unknown'}",
                                f"Activity: {snapshot.get('activity') or 'unknown'}",
                                *(((snapshot.get('texts') or [])[:20])),
                            ]
                        )
                    )

            # ── DM payload polling ──
            dm_slop = max(0, int(self.native.get("dm_latest_turn_slop_px", 64)))
            thread_surface_ready = False
            thread_payload: dict[str, Any] = {}
            if thread_opened:
                thread_surface_ready = await asyncio.to_thread(
                    dm_controller.wait_for_thread_or_request_surface,
                    float(self.native.get("ui_settle_timeout_seconds", 8)),
                )
                if not thread_surface_ready:
                    # Relaxed check: if we're at least in Instagram with a
                    # composer, message list, or message-request surface visible,
                    # treat it as the thread we opened from the creator profile.
                    if await asyncio.to_thread(dm_controller.is_direct_thread_surface) or await asyncio.to_thread(dm_controller.is_message_request_surface):
                        thread_surface_ready = True
                        record("Thread surface confirmed via relaxed DM/message-request detection.")

                if thread_surface_ready:
                    record("Verified creator DM thread surface in native app.")
                    # Use a longer budget if the comment was verified — bot
                    # may take a moment to respond. Shorter if no comment
                    # was posted since we're just checking for existing content.
                    effective_dm_budget = dm_wait_budget if comment_verified else max(8.0, dm_wait_budget * 0.4)
                    poll_deadline = time.time() + effective_dm_budget
                    record(
                        f"DM polling budget: {int(effective_dm_budget)}s "
                        f"(comment_verified={comment_verified})."
                    )
                    while time.time() < poll_deadline:
                        remaining = max(0.5, poll_deadline - time.time())
                        wait_window = min(dm_poll_interval, remaining)
                        thread_payload = await asyncio.to_thread(
                            dm_controller.wait_for_direct_thread_payload,
                            wait_window,
                            latest_turn_slop_px=dm_slop,
                        )
                        message_request_visible = await asyncio.to_thread(dm_controller.is_message_request_surface)
                        if (
                            thread_payload.get("recent_lines")
                            or thread_payload.get("links")
                            or thread_payload.get("cta_labels")
                            or message_request_visible
                        ):
                            if message_request_visible:
                                record("Detected a DM message-request surface in the creator thread.")
                            else:
                                record("Detected DM payload in the creator thread.")
                            break
                        if time.time() < poll_deadline:
                            record(
                                f"No DM payload yet; polling again in {int(dm_poll_interval)}s "
                                f"(remaining budget: {int(max(0, poll_deadline - time.time()))}s)."
                            )
                else:
                    record("Thread opened, but the verified creator-thread surface was not confirmed.")
            else:
                record("Could not confidently open a creator DM thread; collecting current surface.")

            # ── Reconnect Appium driver for clipboard access ──
            # The dm_controller may be a pure ADB controller (no driver) after the
            # profile→Message handoff.  The DM progression needs driver.get_clipboard_text()
            # because `adb shell cmd clipboard` is unsupported on many emulator images.
            if thread_surface_ready and dm_controller.driver is None:
                try:
                    await asyncio.to_thread(dm_controller.connect)
                    record("Reconnected Appium driver on DM controller for clipboard access.")
                except Exception as exc:
                    record(f"Appium driver reconnect failed (ADB-only clipboard): {exc}")

            # ── DM progression (CTA taps, follow, accept, handoff) ──
            if thread_surface_ready:
                progression_rounds = max(1, int(self.native.get("thread_progression_rounds", 3)))
                seen_cta_labels: set[str] = set()
                thread_follow_checked = False
                thread_payload = thread_payload or await asyncio.to_thread(
                    dm_controller.harvest_direct_thread,
                    latest_turn_slop_px=dm_slop,
                )
                # Generic UI harvest mislabels thread chrome as "chips"; use canonical
                # phrases only — ADB/Appium matching is exact (or long-phrase substring).
                quick_reply_labels = list(DEFAULT_QUICK_REPLIES)

                qr_tapped_labels: list[str] = []
                if thread_payload.get("links"):
                    dm_links = _dedupe_keep_order([*dm_links, *(thread_payload.get("links") or [])])
                    record("Recovered direct DM link(s) without needing CTA taps.")
                    progression_rounds = 0
                else:
                    qr_tapped_labels = list(
                        (
                            await asyncio.to_thread(
                                dm_controller.tap_quick_reply_buttons,
                                quick_reply_labels,
                                max(1, int(self.native.get("quick_reply_passes", 3))),
                                latest_turn_slop_px=dm_slop,
                            )
                        )
                        or []
                    )
                    if qr_tapped_labels:
                        record("Tapped quick-reply buttons: " + ", ".join(qr_tapped_labels))
                        await asyncio.sleep(2.0)
                        thread_payload = await asyncio.to_thread(
                            dm_controller.wait_for_direct_thread_payload,
                            float(self.native.get("thread_progression_wait_seconds", 4)),
                            latest_turn_slop_px=dm_slop,
                        )

                def _record_handoff(handoff: dict[str, Any]) -> None:
                    nonlocal dm_links, dm_clipboard_verbatim
                    pkg = handoff.get("package") or "unknown"
                    act = handoff.get("activity") or "unknown"
                    links = handoff.get("links") or []
                    texts = handoff.get("texts") or []
                    exact_url = handoff.get("url")
                    domain = handoff.get("domain")
                    screenshot = handoff.get("screenshot")
                    if screenshot:
                        screenshot_paths.append(screenshot)
                    # Any URL from the in-app browser (clipboard or subtitle) goes to Phase 3.
                    if exact_url:
                        eu = str(exact_url).strip()
                        if _looks_like_url(eu):
                            dm_clipboard_verbatim.append(eu)
                            record(f"Captured URL for Phase 3: {eu}")
                        else:
                            # URL present but failed validation — still preserve any
                            # supplemental links from the handoff dict.
                            dm_links = _dedupe_keep_order([*dm_links, *links])
                    else:
                        dm_links = _dedupe_keep_order([*dm_links, *links])
                    detail_lines: list[str] = []
                    if exact_url:
                        detail_lines.append(f"URL: {exact_url}")
                    elif domain:
                        detail_lines.append(f"In-app browser domain: {domain}")
                    preview = "\n".join(texts[:80]).strip()
                    if preview:
                        detail_lines.append(preview)
                    handoff_notes.append(
                        f"--- EXTERNAL SURFACE ({pkg} / {act}) ---\n"
                        + "\n".join(detail_lines or ["No visible text captured."])
                    )
                    record(f"Post-CTA handoff to {pkg}.")

                # Initial quick-reply taps (e.g. "Click Here") open Instagram's in-app browser but do not
                # update thread_payload with a URL — we must poll for BrowserLite and run ⋮→Copy link here.
                if qr_tapped_labels and not dm_clipboard_verbatim:
                    pr_timeout = float(
                        self.native.get(
                            "post_quick_reply_handoff_timeout_seconds",
                            self.native.get("external_handoff_timeout_seconds", 18),
                        )
                    )
                    record(
                        "Pipeline (emulator): after quick-reply → wait for in-app browser → ⋮ menu → "
                        f"Copy link → clipboard (timeout {max(8.0, pr_timeout):.0f}s)."
                    )
                    h0 = await asyncio.to_thread(
                        dm_controller.wait_for_cta_handoff,
                        max(8.0, pr_timeout),
                    )
                    if h0:
                        _record_handoff(h0)

                async def _tap_cta_and_capture() -> bool:
                    """Tap one CTA, wait for handoff, capture URL. Returns True = break loop now."""
                    nonlocal thread_payload

                    # Snapshot the thread state BEFORE the tap so we can detect
                    # which messages are genuinely NEW (posted by the bot in response).
                    pre_tap_lines: set[str] = set(thread_payload.get("recent_lines") or [])

                    tapped_ctas = await asyncio.to_thread(
                        dm_controller.tap_thread_cta_buttons,
                        1,
                        seen_cta_labels,
                        latest_turn_slop_px=dm_slop,
                    )
                    if not tapped_ctas:
                        return False
                    seen_cta_labels.update(label.lower() for label in tapped_ctas)
                    record("Tapped DM CTA: " + ", ".join(tapped_ctas))

                    handoff = await asyncio.to_thread(
                        dm_controller.wait_for_cta_handoff,
                        float(self.native.get("external_handoff_timeout_seconds", 18)),
                    )
                    if handoff:
                        _record_handoff(handoff)
                        if dm_clipboard_verbatim:
                            record("URL captured — leaving emulator for Phase 3 browser.")
                            return True

                    # No in-app browser opened. The CTA button told the bot server we
                    # tapped; the bot will send back a new DM message (possibly
                    # containing the external URL directly, or another button to tap).
                    # Wait specifically for a NEW message that wasn't visible before
                    # the tap so we don't extract a URL from an old message by mistake.
                    bot_reply_timeout = float(self.native.get("bot_reply_wait_seconds", 10.0))
                    new_payload: dict | None = None

                    def _poll_for_new_message() -> dict | None:
                        deadline = time.time() + bot_reply_timeout
                        while time.time() < deadline:
                            candidate = dm_controller.harvest_direct_thread(
                                latest_turn_slop_px=dm_slop
                            )
                            new_lines = set(candidate.get("recent_lines") or []) - pre_tap_lines
                            if new_lines:
                                return candidate
                            time.sleep(1.0)
                        return None

                    new_payload = await asyncio.to_thread(_poll_for_new_message)

                    if new_payload is not None:
                        thread_payload = new_payload
                        record(
                            "Bot replied with new message after CTA tap — "
                            f"new lines: {set(new_payload.get('recent_lines', [])) - pre_tap_lines}"
                        )
                    else:
                        # Bot hasn't replied yet (or reply was not detected as new).
                        # Fall back to a regular thread payload refresh.
                        thread_payload = await asyncio.to_thread(
                            dm_controller.wait_for_direct_thread_payload,
                            float(self.native.get("thread_progression_wait_seconds", 4)),
                            latest_turn_slop_px=dm_slop,
                        )
                        record("No new bot message detected after CTA — using current thread state.")

                    picked = _first_external_url_from_candidates(
                        _collect_thread_external_url_candidates(thread_payload)
                    )
                    if picked:
                        record(f"External URL from bot reply: {picked}")
                        dm_clipboard_verbatim.append(picked)
                        record("URL captured from thread — leaving emulator for Phase 3 browser.")
                        return True

                    # Absolute last resort: force-restart Instagram once.
                    if (
                        bool(self.native.get("instagram_force_restart_after_cta_no_handoff", True))
                        and (creator or "").strip()
                        and cta_force_restart_attempts[0] < max(0, int(self.native.get("instagram_force_restart_after_cta_max", 1)))
                    ):
                        cta_force_restart_attempts[0] += 1
                        record("CTA produced no URL; force-restarting Instagram once.")
                        res = await asyncio.to_thread(
                            dm_controller.restart_instagram_and_return_to_creator_dm,
                            creator,
                            settle_seconds=float(self.native.get("instagram_restart_settle_seconds", 10.0)),
                        )
                        if res.get("ok"):
                            thread_payload = res.get("thread_payload") or {}
                            seen_cta_labels.clear()
                            record("Instagram relaunched; retrying CTAs next round.")
                    return False

                cta_force_restart_attempts = [0]
                keyword_sent_in_dm = False

                for round_idx in range(1, progression_rounds + 1):
                    if dm_clipboard_verbatim:
                        record("Clipboard URL already captured — skipping remaining rounds.")
                        break

                    record(f"DM progression round {round_idx}/{progression_rounds}.")

                    def _surface_is_in_app_browser() -> bool:
                        return dm_controller.is_in_app_browser_surface() or dm_controller._has_instagram_browser_address_url()

                    if await asyncio.to_thread(_surface_is_in_app_browser):
                        ib_timeout = float(self.native.get("external_handoff_timeout_seconds", 18))
                        record(
                            "Pipeline (emulator): in-app browser foreground — ⋮ → Copy link; "
                            "Phase 3 (desktop) will navigate to the same URL (no manual paste)."
                        )
                        h_ib = await asyncio.to_thread(
                            dm_controller.wait_for_cta_handoff,
                            max(6.0, ib_timeout),
                        )
                        if h_ib:
                            _record_handoff(h_ib)
                        if dm_clipboard_verbatim:
                            record("URL captured for Phase 3 — ending DM progression rounds.")
                            break

                    # 1. Accept message request if visible
                    message_request_visible = await asyncio.to_thread(dm_controller.is_message_request_surface)
                    if message_request_visible:
                        accepted = await asyncio.to_thread(dm_controller.accept_message_request)
                        if accepted:
                            record("Accepted the creator's DM message request.")
                            await asyncio.sleep(1.5)

                    # 2. Follow from thread context (once) — skip if hybrid browser already followed,
                    # so we do not tap "View profile" and leave the DM surface.
                    if not thread_follow_checked:
                        thread_follow_checked = True
                        if follow_preflight_done:
                            record(
                                "Skipping thread-context follow — already completed in hybrid Phase 1 (browser)."
                            )
                        else:
                            follow_state = await asyncio.to_thread(dm_controller.follow_from_thread_context)
                            if follow_state == "followed":
                                record("Followed the creator from thread context.")
                                await asyncio.to_thread(
                                    dm_controller.wait_for_direct_thread,
                                    creator, None,
                                    float(self.native.get("ui_settle_timeout_seconds", 6)),
                                )
                            elif follow_state not in ("not-needed",):
                                record(f"Thread-context follow result: {follow_state}")
                            # If follow opened profile chrome, return to DM thread.
                            if await asyncio.to_thread(dm_controller.is_profile_surface):
                                record("Still on profile after thread follow — pressing back to return to DM.")
                                await asyncio.to_thread(dm_controller.press_back)
                                await asyncio.sleep(1.2)
                                await asyncio.to_thread(dm_controller.press_back)
                                await asyncio.sleep(1.0)

                    # 3. Refresh thread state
                    thread_payload = await asyncio.to_thread(
                        dm_controller.wait_for_direct_thread_payload,
                        float(self.native.get("thread_progression_wait_seconds", 4)),
                        latest_turn_slop_px=dm_slop,
                    )

                    # 3.5 Early direct-URL check — some bots send the external
                    # link in a plain text message without any button.  If the
                    # latest bot message already contains an external URL, capture
                    # it now before trying to tap any CTA or quick-reply buttons.
                    direct_url_early = _first_external_url_from_candidates(
                        _collect_thread_external_url_candidates(thread_payload)
                    )
                    if direct_url_early:
                        dm_clipboard_verbatim.append(direct_url_early)
                        dm_links = _dedupe_keep_order([*dm_links, direct_url_early])
                        record(
                            f"Direct URL in bot message (no button needed): {direct_url_early} — "
                            "capturing for Phase 3."
                        )
                        break

                    # 4. Try CTA buttons
                    pending_ctas = [
                        label for label in thread_payload.get("cta_labels", [])
                        if label.lower() not in seen_cta_labels
                    ]
                    if pending_ctas:
                        should_break = await _tap_cta_and_capture()
                        if should_break:
                            break
                        continue

                    # 5. Try quick-reply buttons
                    qr_retry = await asyncio.to_thread(
                        dm_controller.tap_quick_reply_buttons,
                        quick_reply_labels,
                        1,
                        latest_turn_slop_px=dm_slop,
                    )
                    if qr_retry:
                        record("Tapped quick-reply: " + ", ".join(qr_retry))
                        await asyncio.sleep(2.0)
                        thread_payload = await asyncio.to_thread(
                            dm_controller.wait_for_direct_thread_payload,
                            float(self.native.get("thread_progression_wait_seconds", 4)),
                            latest_turn_slop_px=dm_slop,
                        )
                        pending_ctas = [
                            label for label in thread_payload.get("cta_labels", [])
                            if label.lower() not in seen_cta_labels
                        ]
                        if pending_ctas:
                            should_break = await _tap_cta_and_capture()
                            if should_break:
                                break
                        if not dm_clipboard_verbatim:
                            handoff = await asyncio.to_thread(
                                dm_controller.wait_for_cta_handoff,
                                float(self.native.get("external_handoff_timeout_seconds", 12)),
                            )
                            if handoff:
                                _record_handoff(handoff)
                        if dm_clipboard_verbatim:
                            record("URL captured after quick-reply — leaving emulator for Phase 3.")
                            break
                        continue

                    # 6. No buttons/CTAs: try typing the engage keyword into the DM composer
                    if not keyword_sent_in_dm and engage_keyword:
                        sent = await asyncio.to_thread(
                            dm_controller.send_thread_message, engage_keyword,
                        )
                        if sent:
                            keyword_sent_in_dm = True
                            record(f"Sent engage keyword '{engage_keyword}' in the DM composer.")
                            await asyncio.sleep(3.0)
                            thread_payload = await asyncio.to_thread(
                                dm_controller.wait_for_direct_thread_payload,
                                float(self.native.get("thread_progression_wait_seconds", 6)),
                                latest_turn_slop_px=dm_slop,
                            )
                            pending_ctas = [
                                label for label in thread_payload.get("cta_labels", [])
                                if label.lower() not in seen_cta_labels
                            ]
                            if pending_ctas:
                                should_break = await _tap_cta_and_capture()
                                if should_break:
                                    break
                            continue

                    record("No actionable controls in this round.")

                # ── Post-loop: URL already captured → skip all emulator work ──
                if dm_clipboard_verbatim:
                    record(
                        "URL captured during DM progression — "
                        "closing emulator immediately for Phase 3 browser handoff."
                    )
                else:
                    lines: list[str] = []
                    if thread_payload.get("header_title"):
                        lines.append(f"Thread: {thread_payload['header_title']}")
                    if thread_payload.get("header_subtitle"):
                        lines.append(f"Status: {thread_payload['header_subtitle']}")
                    lines.extend(thread_payload.get("recent_lines", []))
                    dm_text = "\n".join(lines).strip()
                    dm_links = _dedupe_keep_order([*dm_links, *thread_payload.get("links", [])])
                    record(
                        "Native DM harvest: "
                        f"{len(thread_payload.get('recent_lines', []))} structured items, "
                        f"{len(thread_payload.get('links', []))} URLs."
                    )

                    def _recover_clipboard_external_url() -> str | None:
                        """First http(s) URL string in clipboard text (verbatim), if any."""
                        text = ""
                        try:
                            if getattr(dm_controller, "driver", None):
                                text = str(dm_controller.driver.get_clipboard_text() or "")
                        except Exception:
                            pass
                        if not (text or "").strip():
                            text = dm_controller._adb_get_clipboard_text()
                        text = (text or "").strip()
                        for m in re.finditer(r"https?://[^\s<>\")']+", text):
                            cand = m.group(0).rstrip(".,);\"'")
                            if _looks_like_url(cand):
                                return cand
                        return None

                    cu = await asyncio.to_thread(_recover_clipboard_external_url)
                    if cu:
                        dm_clipboard_verbatim.append(cu)
                        dm_links = _dedupe_keep_order([*dm_links, cu])
                        record(f"Recovered external URL from device clipboard: {cu}")

                    # Final fallback: scan the last thread_payload text lines for any
                    # plain-text URLs the creator typed directly into the DM (e.g.
                    # "grab it here: https://example.com/..."). Only runs if clipboard
                    # recovery also came up empty.
                    if not dm_clipboard_verbatim:
                        final_text_candidates = _collect_thread_external_url_candidates(thread_payload)
                        final_text_url = _first_external_url_from_candidates(final_text_candidates)
                        if final_text_url:
                            dm_clipboard_verbatim.append(final_text_url)
                            dm_links = _dedupe_keep_order([*dm_links, final_text_url])
                            record(f"Final DM text-URL sweep recovered: {final_text_url}")
            else:
                page_source = await asyncio.to_thread(dm_controller.dump_page_source)
                blobs = _extract_text_blobs(page_source)
                visible_links = await asyncio.to_thread(dm_controller.visible_links)
                dm_links = _dedupe_keep_order([*dm_links, *_extract_links_from_texts(blobs), *visible_links])
                dm_text = "\n".join(blobs[:300]).strip()
                record(
                    f"Fallback native surface harvest: {len(blobs)} text nodes, {len(dm_links)} URLs."
                )

            if dm_clipboard_verbatim:
                if bool(self.native.get("exit_native_after_clipboard_url", True)):
                    try:
                        await asyncio.to_thread(
                            dm_controller.leave_in_app_browser_for_phase_handoff,
                            creator,
                        )
                        record("Exited Instagram's in-app browser before desktop Phase 3.")
                    except Exception as exc:
                        record(f"Could not exit Instagram's in-app browser before Phase 3: {exc}")
                    should_shutdown_emulator_for_phase3 = bool(status.use_emulator)
                record("Skipping final native screenshot — clipboard handoff already left in-app browser for Phase 3.")
            else:
                final_surface = await asyncio.to_thread(
                    dm_controller.capture_surface_snapshot, "instagram-native-final"
                )
                if final_surface.get("screenshot"):
                    screenshot_paths.append(final_surface["screenshot"])
        finally:
            await asyncio.to_thread(controller.close)
            if dm_controller is not controller:
                await asyncio.to_thread(dm_controller.close)
            if should_shutdown_emulator_for_phase3:
                try:
                    stopped = await emulator.shutdown_launched_emulator(serial)
                    if stopped:
                        record(f"Closed emulator {serial} before desktop Phase 3.")
                except Exception as exc:
                    record(f"Could not close emulator before desktop Phase 3: {exc}")

        text_parts = []
        if caption_text:
            text_parts.append(f"--- REEL CAPTION ---\n{caption_text}")
        if dm_text:
            text_parts.append(f"--- INSTAGRAM NATIVE DM ---\n{dm_text}")
        text_parts.extend(handoff_notes)
        if screenshot_paths:
            text_parts.append(
                "--- NATIVE SCREENSHOTS ---\n" + "\n".join(_dedupe_keep_order(screenshot_paths))
            )
        if native_trace:
            text_parts.append("--- NATIVE AUTOMATION TRACE ---\n" + "\n".join(native_trace))

        combined = "\n\n".join(part for part in text_parts if part).strip()
        if not combined:
            return None

        native_title = ""
        if thread_payload:
            for line in reversed(thread_payload.get("recent_lines", [])):
                if line.startswith("Card: "):
                    native_title = line.removeprefix("Card: ").strip()
                    break
            if not native_title and thread_payload.get("header_title"):
                native_title = str(thread_payload.get("header_title") or "").strip()

        verbatim = _dedupe_keep_order(dm_clipboard_verbatim)
        if verbatim:
            # `links` mirrors clipboard-captured URLs when present; orchestrator Phase 3 uses
            # `instagram_native_clipboard_urls` only (no host-filter fallbacks on scraped URLs).
            dm_links = verbatim
            record(
                f"Phase 3: {len(verbatim)} clipboard URL(s) only (no Discord/GitHub scrape from in-app WebView)."
            )
        else:
            dm_links = prioritize_native_followup_links(dm_links)

        return RawContent(
            source_url=reel_url,
            source_type="instagram_dm_native",
            title=native_title or (preflight.title if preflight else None) or "Instagram Native DM",
            text=combined,
            links=dm_links,
            creator=creator,
            gated_type=gated_type,
            engage_keyword=engage_keyword,
            instagram_native_clipboard_urls=verbatim,
        )
