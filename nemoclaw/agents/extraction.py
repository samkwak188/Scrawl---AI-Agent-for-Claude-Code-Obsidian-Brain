"""
NemoClaw Extraction Agent

Uses browser-use to navigate to URLs, follow links, and extract
the actual content behind gated posts and landing pages.
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import re
import subprocess
import sys
from typing import Any
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from browser_use import Agent, Browser, Tools, ActionResult

from nemoclaw.models import RawContent
from nemoclaw.agents.prompts import (
    EXTRACTION_SYSTEM_PROMPT,
    EXTRACTION_TASK_TEMPLATE,
    EXTRACTION_NATIVE_DEEP_TASK,
    EXTRACTION_GITHUB_TASK,
    EXTRACTION_BIO_LINK_TASK,
)
from nemoclaw.utils import (
    extract_youtube_urls_from_text,
    is_github_url,
    is_google_docs_document_url,
    is_notion_public_page_url,
    is_youtube_url,
    normalize_github_repo_url,
    normalize_google_docs_url,
)

from nemoclaw.agents.github_repo import extract_github_repo

logger = logging.getLogger("nemoclaw.extraction")

_JS_DOM_TEXT = r"""() => {
  const t = (el) => (el && el.innerText) ? el.innerText : '';
  let out = t(document.body);
  document.querySelectorAll('iframe').forEach((f) => {
    try {
      const d = f.contentDocument;
      if (d && d.body) out += '\n' + t(d.body);
    } catch (e) {}
  });
  return out || '';
}"""

_JS_COLLECT_URLS = r"""() => {
  const out = new Set();
  const add = (h) => { if (h && typeof h === 'string' && h.startsWith('http')) out.add(h); };
  document.querySelectorAll('a[href]').forEach((a) => add(a.href));
  document.querySelectorAll('img[src], img[data-src]').forEach((im) => {
    add(im.src);
    const ds = im.getAttribute('data-src');
    if (ds) add(ds);
  });
  document.querySelectorAll('picture source[src], source[src]').forEach((s) => add(s.src));
  document.querySelectorAll('video[src], video source[src], audio[src]').forEach((v) => add(v.src));
  document.querySelectorAll('iframe[src]').forEach((f) => add(f.src));
  document.querySelectorAll('meta[property="og:image"], meta[name="twitter:image"]').forEach((m) => {
    const c = m.getAttribute('content');
    if (c && c.startsWith('http')) out.add(c);
  });
  return JSON.stringify(Array.from(out));
}"""

# Public Notion Site / notion.so: innerText on body misses nested scrollers; leaf [data-block-id] works.
_JS_NOTION_PUBLIC_TEXT = r"""() => {
  const pickLongest = (selectors) => {
    let best = "";
    for (const sel of selectors) {
      const el = document.querySelector(sel);
      if (!el) continue;
      const t = (el.innerText || "").trim();
      if (t.length > best.length) best = t;
    }
    return best;
  };
  const roots = [
    ".notion-page-content-inner",
    ".notion-page-content",
    "div.notion-scroller",
    "div.notion-page-scroller",
    "[class*='notion-page-content-inner']",
    ".notion-frame",
    "#notion-app main",
    "main",
    "#notion-app"
  ];
  let body = pickLongest(roots);
  if (body.length > 1200) return body;

  const leaves = [];
  const seen = new Set();
  document.querySelectorAll("[data-block-id]").forEach((el) => {
    if (el.querySelector("[data-block-id]")) return;
    const t = (el.innerText || "").trim();
    if (t.length < 1) return;
    if (seen.has(t)) return;
    seen.add(t);
    leaves.push(t);
  });
  const stitched = leaves.join("\n\n");
  if (stitched.length > body.length) body = stitched;
  if (body.length > 200) return body;
  const fallback = (document.body && document.body.innerText) ? document.body.innerText.trim() : "";
  return fallback.length > body.length ? fallback : body;
}"""


async def _notion_lazy_scroll(page: Any, rounds: int) -> None:
    """Scroll the main window so Notion lazy-renders blocks (virtualized lists)."""
    n = max(1, int(rounds))
    for _ in range(n):
        try:
            await page.evaluate(
                """() => {
              const h = Math.max(600, Math.min(1400, (document.scrollingElement || document.body).scrollHeight / 5 + 200));
              window.scrollBy(0, h);
            }"""
            )
        except Exception:
            try:
                await page.evaluate("window.scrollBy(0, 800)")
            except Exception:
                pass
        await asyncio.sleep(0.38)


async def _notion_dom_text_blob(page: Any) -> str:
    """Full text from a loaded Notion public page (main window)."""
    try:
        t = (await page.evaluate(_JS_NOTION_PUBLIC_TEXT) or "").strip()
    except Exception:
        t = ""
    return t


async def _notion_recovery_raw(browser: Browser, url: str, creator: str, config: dict) -> RawContent | None:
    """
    Last-resort capture for Notion when select-all and the browser-use tool fail.
    Heavy scroll + DOM scrape only (no LLM).
    """
    if not is_notion_public_page_url(url):
        return None
    ex = config.get("extraction") or {}
    work = (url or "").strip()
    try:
        cur = (await browser.get_current_page_url() or "").strip()
    except Exception:
        cur = ""
    if _must_navigate_for_extraction(cur, work):
        try:
            await browser.navigate_to(work, new_tab=False)
        except Exception:
            return None

    await asyncio.sleep(max(4.0, float(ex.get("select_all_settle_seconds", 10))))
    page = await browser.get_current_page()
    if page is None:
        return None

    rounds = max(18, int(ex.get("notion_scroll_rounds", 12)) + 8)
    await _notion_lazy_scroll(page, rounds)
    await asyncio.sleep(1.8)

    chunks: list[str] = []
    try:
        nb = await _notion_dom_text_blob(page)
        if nb:
            chunks.append(nb)
    except Exception:
        pass
    try:
        frame_blob = await _inner_text_from_frames(page)
        if frame_blob and len(frame_blob.strip()) > 40:
            chunks.append(frame_blob.strip())
    except Exception:
        pass

    blob = max(chunks, key=len) if chunks else ""
    blob = (blob or "").strip()
    if len(blob) < 40:
        return None

    title = ""
    try:
        title = (await browser.get_current_page_title() or "").strip()
    except Exception:
        pass

    return RawContent(
        source_url=work,
        source_type="landing_page",
        title=title or None,
        text="--- NOTION DOM RECOVERY ---\n" + blob[: int(ex.get("select_all_max_chars", 400_000))],
        links=[work],
        creator=creator,
    )

_GOOGLE_DOC_ID_RE = re.compile(r"/document/d/([a-zA-Z0-9_-]+)", re.I)


def _google_document_id(url: str) -> str | None:
    m = _GOOGLE_DOC_ID_RE.search(url or "")
    return m.group(1) if m else None


def _looks_like_html_login_or_error(body: bytes) -> bool:
    if not body:
        return True
    head = body[:800].lstrip().lower()
    return head.startswith(b"<!doctype") or head.startswith(b"<html") or b"sign in" in head[:400]


def _try_fetch_google_doc_export_txt(url: str) -> str | None:
    """
    Plain-text export for link-shared / public Google Docs (no OAuth).
    Private docs return HTML sign-in; caller should treat that as failure.
    """
    doc_id = _google_document_id(url)
    if not doc_id:
        return None
    endpoints = (
        f"https://docs.google.com/document/d/{doc_id}/export?format=txt",
        "https://docs.google.com/feeds/download/documents/export/Export?"
        f"id={doc_id}&exportFormat=txt",
    )
    headers = {"User-Agent": "Mozilla/5.0 (compatible; SigNal-Extraction/1.1)"}
    for ep in endpoints:
        try:
            req = Request(ep, headers=headers)
            with urlopen(req, timeout=45) as resp:
                raw = resp.read(2_000_000)
            if _looks_like_html_login_or_error(raw):
                continue
            text = raw.decode("utf-8", errors="replace").strip()
            low = text[:800].lower()
            if low.startswith("<!doctype") or "<html" in low:
                continue
            if len(text) >= 80:
                return text
        except Exception:
            continue
    return None


def _merge_dom_frame_texts(parts: list[str]) -> str:
    """Drop fragments that are fully contained in a longer chunk."""
    clean = sorted({p.strip() for p in parts if p and len(p.strip()) > 25}, key=len, reverse=True)
    kept: list[str] = []
    for p in clean:
        if any(p in k for k in kept):
            continue
        kept.append(p)
    return "\n\n".join(kept).strip()


async def _inner_text_from_frames(page: Any) -> str:
    """Merge body innerText from the main document and same-origin iframes."""
    parts: list[str] = []
    try:
        main = (await page.evaluate(_JS_DOM_TEXT) or "").strip()
        if main:
            parts.append(main)
    except Exception:
        pass
    try:
        frames = list(page.frames)
    except Exception:
        frames = []
    main_frame = getattr(page, "main_frame", None)
    seen: set[str] = set()
    for fr in frames:
        if fr is main_frame:
            continue
        key = ""
        try:
            key = (fr.url or "").strip()
        except Exception:
            key = ""
        if key in seen:
            continue
        seen.add(key)
        try:
            blob = (
                await fr.evaluate(
                    """() => {
              const t = (el) => (el && el.innerText) ? el.innerText : '';
              let out = t(document.body);
              document.querySelectorAll('iframe').forEach((f) => {
                try {
                  const d = f.contentDocument;
                  if (d && d.body) out += '\\n' + t(d.body);
                } catch (e) {}
              });
              return out || '';
            }"""
                )
                or ""
            ).strip()
            if blob and len(blob) > 30:
                parts.append(blob)
        except Exception:
            continue
    return _merge_dom_frame_texts(parts)


async def _best_select_all_clipboard_from_frames(page: Any, mod: str) -> tuple[str, str]:
    """
    Google Docs / editors often keep real text in a child frame. Find the frame whose
    selection is longest after Cmd/Ctrl+A, then copy from that frame.
    """
    best_sel = ""
    best_frame = None
    try:
        frames = list(page.frames)
    except Exception:
        frames = []

    def _frame_sort_key(fr: Any) -> tuple[int, int]:
        u = ""
        try:
            u = (fr.url or "").lower()
        except Exception:
            u = ""
        pri = 2
        if "/document/d/" in u or "docs.google.com/document" in u:
            pri = 0
        elif "docs.google.com" in u:
            pri = 1
        return (pri, -len(u))

    ordered = sorted(frames, key=_frame_sort_key)
    # Cap work on heavy sites
    for fr in ordered[:32]:
        try:
            await fr.click("body", timeout=1200, force=True)
        except Exception:
            try:
                await fr.click("canvas", timeout=800, force=True)
            except Exception:
                continue
        await asyncio.sleep(0.12)
        try:
            await fr.press("body", f"{mod}+a")
        except Exception:
            try:
                await fr.press("canvas", f"{mod}+a")
            except Exception:
                continue
        await asyncio.sleep(0.28)
        try:
            sel = (
                await fr.evaluate(
                    "() => (window.getSelection() && window.getSelection().toString()) || ''"
                )
                or ""
            ).strip()
        except Exception:
            sel = ""
        if len(sel) > len(best_sel):
            best_sel = sel
            best_frame = fr

    clip = ""
    if best_frame is not None:
        try:
            await best_frame.press("body", f"{mod}+c")
        except Exception:
            try:
                await best_frame.press("canvas", f"{mod}+c")
            except Exception:
                pass
        await asyncio.sleep(0.45)
        clip = _read_system_clipboard()
    return best_sel, (clip or "").strip()


def _read_system_clipboard() -> str:
    try:
        if sys.platform == "darwin":
            r = subprocess.run(
                ["pbpaste"], capture_output=True, text=True, timeout=6, check=False
            )
            return (r.stdout or "").strip()
        if sys.platform.startswith("linux"):
            for cmd in (
                ["xclip", "-selection", "clipboard", "-out"],
                ["wl-paste"],
            ):
                try:
                    r = subprocess.run(cmd, capture_output=True, text=True, timeout=6, check=False)
                    if r.returncode == 0 and (r.stdout or "").strip():
                        return r.stdout.strip()
                except FileNotFoundError:
                    continue
        if sys.platform == "win32":
            r = subprocess.run(
                ["powershell", "-NoProfile", "-Command", "Get-Clipboard"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            return (r.stdout or "").strip()
    except Exception:
        pass
    return ""


def _host_matches(current: str, target: str) -> bool:
    try:
        a = urlparse((current or "").strip()).hostname or ""
        b = urlparse((target or "").strip()).hostname or ""
        return bool(a and b and a.lower().rstrip(".") == b.lower().rstrip("."))
    except Exception:
        return False


def _must_navigate_for_extraction(current: str, target: str) -> bool:
    """Same host is not enough for Google Docs (mobilebasic vs /edit)."""
    cur = (current or "").strip()
    tgt = (target or "").strip()
    if not _host_matches(cur, tgt):
        return True
    if is_google_docs_document_url(tgt) or is_google_docs_document_url(cur):
        return normalize_google_docs_url(cur).rstrip("/") != normalize_google_docs_url(tgt).rstrip("/")
    return False


def _pick_best_agent_raw_contents(
    items: list[RawContent],
    source_url: str,
    creator: str,
    *,
    is_github: bool,
) -> RawContent | None:
    """After browser-use, keep the longest text capture; merge links from all tool calls."""
    rows = [r for r in items if r and (r.text or "").strip()]
    if not rows:
        return None
    best = max(rows, key=lambda r: len((r.text or "").strip()))
    st = "github_repo" if is_github else "landing_page"
    seen: set[str] = set()
    merged: list[str] = []
    for r in sorted(rows, key=lambda x: len(x.text or ""), reverse=True):
        for link in r.links or []:
            u = (link or "").strip()
            if u and u not in seen:
                seen.add(u)
                merged.append(u)
    canon = (source_url or "").strip()
    if canon and canon not in seen:
        merged.insert(0, canon)
    return RawContent(
        source_url=canon or (best.source_url or ""),
        source_type=st,
        title=best.title,
        text=(best.text or "").strip(),
        links=merged[:80],
        creator=creator or best.creator,
    )


async def _extract_full_page_via_select_all(
    browser: Browser,
    url: str,
    creator: str,
    config: dict,
    *,
    deep: bool = False,
) -> RawContent | None:
    """
    Prefer select-all + selection text + system clipboard + DOM innerText over a long
    browser-use agent loop (faster, fuller body for Docs / long pages).
    """
    ex = config.get("extraction") or {}
    if not ex.get("select_all_first", True):
        return None

    settle = float(ex.get("select_all_settle_seconds", 10))
    if deep:
        settle = max(settle, 14.0)
    min_chars = int(ex.get("select_all_min_chars", 200))
    max_chars = int(ex.get("select_all_max_chars", 400_000))
    yt_max = max(0, int(ex.get("enrich_page_youtube_max", 5)))
    enrich_yt = bool(ex.get("enrich_page_youtube", True))

    try:
        cur = (await browser.get_current_page_url() or "").strip()
    except Exception:
        cur = ""
    if _must_navigate_for_extraction(cur, url):
        try:
            await browser.navigate_to(url.strip(), new_tab=False)
        except Exception as nav_exc:
            logger.debug("select-all path navigate failed: %s", nav_exc)
            return None

    await asyncio.sleep(max(2.0, settle))

    page = await browser.get_current_page()
    if page is None:
        return None

    if is_notion_public_page_url((url or "").strip()):
        try:
            nr = max(10, int(ex.get("notion_scroll_rounds", 12)))
            await _notion_lazy_scroll(page, nr)
            await asyncio.sleep(1.2)
        except Exception as exc:
            logger.debug("Notion lazy scroll (select-all path): %s", exc)

    title = ""
    try:
        title = (await browser.get_current_page_title() or "").strip()
    except Exception:
        pass

    try:
        effective_url = (await browser.get_current_page_url() or url or "").strip()
    except Exception:
        effective_url = (url or "").strip()

    export_txt = ""
    if ex.get("try_google_doc_export", True):
        export_txt = (
            await asyncio.to_thread(_try_fetch_google_doc_export_txt, effective_url) or ""
        ).strip()

    dom_blob = ""
    try:
        dom_blob = await _inner_text_from_frames(page)
    except Exception as dom_exc:
        logger.debug("DOM text (frames) failed: %s", dom_exc)
        try:
            dom_blob = (await page.evaluate(_JS_DOM_TEXT) or "").strip()
        except Exception:
            dom_blob = ""

    link_list: list[str] = []
    try:
        raw_json = await page.evaluate(_JS_COLLECT_URLS)
        if raw_json:
            link_list = json.loads(raw_json)
    except Exception:
        link_list = []

    mod = "Meta" if sys.platform == "darwin" else "Control"
    sel_text, clip = await _best_select_all_clipboard_from_frames(page, mod)
    if len(sel_text) < 120:
        try:
            await page.bring_to_front()
        except Exception:
            pass
        try:
            await page.press(f"{mod}+a")
            await asyncio.sleep(0.35)
            sel_top = (
                await page.evaluate(
                    "() => (window.getSelection() && window.getSelection().toString()) || ''"
                )
                or ""
            ).strip()
            if len(sel_top) > len(sel_text):
                sel_text = sel_top
                try:
                    await page.press(f"{mod}+c")
                    await asyncio.sleep(0.45)
                    clip = _read_system_clipboard().strip()
                except Exception:
                    pass
        except Exception as sel_exc:
            logger.debug("Top-level select-all fallback failed: %s", sel_exc)

    min_chunk = max(1, int(ex.get("select_all_min_chunk_chars", 12)))
    raw_chunks: list[str] = []
    if export_txt and len(export_txt) >= 40:
        raw_chunks.append(
            "--- GOOGLE DOC EXPORT (plain text via HTTP; omit if sign-in HTML) ---\n" + export_txt
        )
    for c in (sel_text, clip, dom_blob):
        t = (c or "").strip()
        if t and len(t) >= min_chunk:
            raw_chunks.append(t)

    if is_notion_public_page_url(effective_url) or is_notion_public_page_url((url or "").strip()):
        try:
            nd = await _notion_dom_text_blob(page)
            if nd and len(nd.strip()) >= 30:
                raw_chunks.append("--- NOTION DOM (structured) ---\n\n" + nd.strip())
        except Exception as exc:
            logger.debug("Notion DOM scrape failed: %s", exc)

    if not raw_chunks:
        logger.warning(
            "select-all path: no capture chunks (export=%d sel=%d clip=%d dom=%d chars)",
            len(export_txt),
            len(sel_text),
            len(clip),
            len(dom_blob),
        )
        return None

    primary = max(raw_chunks, key=len)
    extras: list[str] = []
    for c in raw_chunks:
        if c is primary:
            continue
        if c in primary or primary in c:
            continue
        extras.append(c)

    combined = primary[:max_chars]
    if extras:
        combined += (
            "\n\n--- ADDITIONAL CAPTURE (DOM or clipboard overlap) ---\n\n"
            + "\n\n".join(e[: min(len(e), 120_000)] for e in extras[:5])
        )
        combined = combined[:max_chars]

    eff_min = min_chars
    if is_notion_public_page_url(effective_url) or is_notion_public_page_url((url or "").strip()):
        eff_min = min(min_chars, max(40, int(ex.get("notion_min_chars", 80))))

    if len(combined.strip()) < eff_min:
        logger.warning(
            "select-all path: merged text below min_chars=%d (eff_min=%d, got %d); export=%d sel=%d clip=%d dom=%d",
            min_chars,
            eff_min,
            len(combined.strip()),
            len(export_txt),
            len(sel_text),
            len(clip),
            len(dom_blob),
        )
        return None

    text_body = f"--- SELECT-ALL / FULL PAGE TEXT ---\n{combined.strip()}"

    seen_img: set[str] = set()
    img_lines: list[str] = []
    for href in link_list:
        low = href.lower()
        if any(
            low.split("?", 1)[0].endswith(ext)
            for ext in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg", ".avif")
        ):
            if href not in seen_img:
                seen_img.add(href)
                img_lines.append(href)
        elif "/image" in low or "imgur" in low or "i.imgur" in low:
            if href not in seen_img:
                seen_img.add(href)
                img_lines.append(href)

    if img_lines:
        text_body += (
            "\n\n--- PAGE IMAGE URLS (reference; describe relevance in analysis) ---\n"
            + "\n".join(img_lines[:40])
        )

    seen_vid: set[str] = set()
    vid_lines: list[str] = []
    for href in link_list:
        low = (href or "").lower()
        if is_youtube_url(href):
            continue
        if any(
            tok in low
            for tok in (
                "vimeo.com",
                ".mp4",
                ".webm",
                ".m3u8",
                "video.google",
            )
        ) or ("/embed/" in low and "youtube" not in low):
            if href not in seen_vid:
                seen_vid.add(href)
                vid_lines.append(href)
    if vid_lines:
        text_body += (
            "\n\n--- PAGE VIDEO / STREAM URLS (reference; infer role from URL and page text) ---\n"
            + "\n".join(vid_lines[:30])
        )

    yt_candidates: list[str] = []
    if enrich_yt and yt_max:
        for u in link_list:
            if is_youtube_url(u):
                yt_candidates.append(u)
        yt_candidates.extend(
            extract_youtube_urls_from_text(combined, max_urls=yt_max + 4)
        )
        yt_seen: set[str] = set()
        yt_ordered: list[str] = []
        for u in yt_candidates:
            if u in yt_seen:
                continue
            yt_seen.add(u)
            yt_ordered.append(u)
            if len(yt_ordered) >= yt_max:
                break
        if yt_ordered:
            from nemoclaw.agents.youtube import extract_youtube

            for yu in yt_ordered:
                try:
                    yt_raw = await extract_youtube(yu)
                    if yt_raw and (yt_raw.text or "").strip():
                        text_body += (
                            f"\n\n--- EMBEDDED YOUTUBE (from page): "
                            f"{yt_raw.title or yu} ---\n{yt_raw.text}"
                        )
                except Exception as yt_exc:
                    logger.debug("Page YouTube enrich failed for %s: %s", yu, yt_exc)

    dedup_links = list(dict.fromkeys([*link_list, url]))[:80]

    logger.info(
        "Full-page extract (select-all path): %d chars, %d links, title=%r",
        len(text_body),
        len(dedup_links),
        (title or "")[:80],
    )

    return RawContent(
        source_url=url,
        source_type="landing_page",
        title=title or None,
        text=text_body,
        links=dedup_links,
        creator=creator,
    )

# browser-use's built-in `extract` action uses these fields; models often merge them into
# nemoclaw_record_page calls. Accept and ignore so AgentOutput validation does not fail
# (ActionModel subclasses use extra='forbid').
_IGNORE_EXTRACT_SHAPE = """\
Also accepted but ignored (do not use on purpose): extract_links, extract_images, \
start_from_char, already_collected — only title, content, and links are stored."""


def _raw_from_pdf_bytes(data: bytes, source_url: str, creator: str) -> RawContent | None:
    try:
        from pypdf import PdfReader
    except ImportError:
        return None
    try:
        reader = PdfReader(io.BytesIO(data))
        parts: list[str] = []
        for page in reader.pages:
            parts.append(page.extract_text() or "")
        text = "\n\n".join(parts).strip()
        if not text:
            return None
        return RawContent(
            source_url=source_url,
            source_type="landing_page",
            title=None,
            text=text,
            links=[source_url],
            creator=creator,
        )
    except Exception:
        return None


def _try_fetch_text_static_sync(url: str, creator: str, min_chars: int = 300) -> RawContent | None:
    """
    Lightweight HTTP GET + HTML-tag stripping for static pages that don't need JavaScript.

    Used as a fallback when browser-use returns fewer than ``min_chars`` of text — covers
    blog posts, course landing pages, and any server-rendered HTML that the browser agent
    failed to capture.  Does NOT handle SPAs or Cloudflare-protected sites.
    """
    from html.parser import HTMLParser

    class _TextExtractor(HTMLParser):
        _SKIP = frozenset(("script", "style", "noscript", "nav", "footer", "head", "svg"))

        def __init__(self) -> None:
            super().__init__()
            self._depth = 0
            self.parts: list[str] = []

        def handle_starttag(self, tag: str, attrs: list) -> None:
            if tag in self._SKIP:
                self._depth += 1

        def handle_endtag(self, tag: str) -> None:
            if tag in self._SKIP:
                self._depth = max(0, self._depth - 1)

        def handle_data(self, data: str) -> None:
            if not self._depth:
                t = data.strip()
                if t:
                    self.parts.append(t)

    try:
        req = Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; SigNal/1.1)"})
        with urlopen(req, timeout=30) as resp:
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if "html" not in ctype and "text/plain" not in ctype:
                return None
            raw = resp.read(2_000_000)
        html = raw.decode("utf-8", errors="replace")
        parser = _TextExtractor()
        parser.feed(html)
        text = "\n".join(parser.parts).strip()
        if len(text) < min_chars:
            return None
        return RawContent(
            source_url=url,
            source_type="landing_page",
            title=None,
            text="--- HTTP STATIC FETCH ---\n" + text[:200_000],
            links=[url],
            creator=creator,
        )
    except Exception:
        return None


def _try_fetch_pdf_sync(url: str, creator: str) -> RawContent | None:
    """If URL is a PDF (by Content-Type or path), extract text without browser-use."""
    try:
        req = Request(url, headers={"User-Agent": "SigNal-Extraction/1.0"})
        with urlopen(req, timeout=60) as resp:
            ctype = (resp.headers.get("Content-Type") or "").lower()
            data = resp.read(20_000_000)
        path_lower = url.lower().split("?", 1)[0]
        if "application/pdf" not in ctype and not path_lower.endswith(".pdf"):
            return None
        return _raw_from_pdf_bytes(data, url, creator)
    except Exception:
        return None


class ExtractionAgent:
    """
    Browser-use agent that extracts actual content from URLs,
    landing pages, link aggregators, and GitHub repos.
    """

    def __init__(self, llm: Any, browser: Browser, config: dict):
        self.llm = llm
        self.browser = browser
        self.config = config
        self._extracted: list[RawContent] = []

    def _finalize_agent_lightning_extract(
        self, raw: RawContent | None, source_url: str, stage: str
    ) -> RawContent | None:
        try:
            from nemoclaw.training.agent_lightning_hooks import record_extraction_for_lightning

            record_extraction_for_lightning(
                self.config, source_url=source_url, raw=raw, stage=stage
            )
        except Exception:
            pass
        return raw

    async def extract_from_url(self, url: str, creator: str = "", *, deep: bool = False) -> RawContent | None:
        """
        Navigate to a URL and extract all useful technical content.

        Automatically detects if the URL is a GitHub repo and uses
        a specialized extraction prompt.

        ``deep=True`` uses a longer task and higher action budget for native Instagram follow-up URLs.
        """
        self._extracted = []

        if is_github_url(url):
            url = normalize_github_repo_url(url)
            gh_first = await extract_github_repo(url, creator=creator, config=self.config)
            if gh_first and gh_first.text.strip():
                su = gh_first.source_url or url
                return self._finalize_agent_lightning_extract(gh_first, su, "github")

        pdf_first = await asyncio.to_thread(_try_fetch_pdf_sync, url, creator)
        if pdf_first:
            su = pdf_first.source_url or url
            return self._finalize_agent_lightning_extract(pdf_first, su, "pdf")

        work_url = (
            normalize_google_docs_url(url) if is_google_docs_document_url(url) else (url or "").strip()
        )
        if work_url != (url or "").strip() and is_google_docs_document_url(url):
            logger.info("Google Doc URL normalized for extraction: %s", work_url[:120])

        ex_cfg = self.config.get("extraction") or {}
        if (
            is_google_docs_document_url(work_url)
            and ex_cfg.get("google_doc_export_first", True)
            and ex_cfg.get("try_google_doc_export", True)
        ):
            export = await asyncio.to_thread(_try_fetch_google_doc_export_txt, work_url)
            min_c = int(ex_cfg.get("google_doc_export_min_chars", 400))
            if export and len(export.strip()) >= min_c:
                logger.info(
                    "Google Doc HTTP export fast path: %d chars (skips select-all and agent)",
                    len(export),
                )
                rc = RawContent(
                    source_url=work_url,
                    source_type="landing_page",
                    title=None,
                    text="--- GOOGLE DOC EXPORT (plain text) ---\n\n" + export.strip(),
                    links=[work_url],
                    creator=creator,
                )
                return self._finalize_agent_lightning_extract(rc, work_url, "google_doc_export")

        if ex_cfg.get("select_all_first", True):
            try:
                sel_raw = await _extract_full_page_via_select_all(
                    self.browser, work_url, creator, self.config, deep=deep
                )
                if sel_raw and (sel_raw.text or "").strip():
                    return self._finalize_agent_lightning_extract(sel_raw, work_url, "select_all")
            except Exception as exc:
                logger.warning("Select-all extract failed; using browser-use agent: %s", exc)

        if is_notion_public_page_url(work_url):
            try:
                notion_only = await _notion_recovery_raw(self.browser, work_url, creator, self.config)
                need = max(120, int(ex_cfg.get("notion_min_chars", 80)))
                if notion_only and len((notion_only.text or "").strip()) >= need:
                    logger.info(
                        "Notion public page: DOM-only capture (%d chars) — skipping browser-use agent",
                        len(notion_only.text or ""),
                    )
                    return self._finalize_agent_lightning_extract(notion_only, work_url, "notion_dom_only")
            except Exception as exc:
                logger.debug("Notion pre-agent DOM capture failed: %s", exc)

        # Distinct tool name so the model cannot collide with browser-use file/extract schemas.
        tools = Tools(exclude_actions=["write_file", "replace_file"])

        @tools.action(
            description=(
                "REQUIRED: persist extracted page knowledge. Call exactly ONCE when the full document is captured. "
                "content must be the COMPLETE substantive text (verbatim where possible): every heading, list, "
                "prompt template, example, and rule — not a summary. If you already called this tool, use done "
                "instead of calling again. Parameters: title (string), content (full body string), "
                "links (comma-separated URL string, or empty). "
                + _IGNORE_EXTRACT_SHAPE
            )
        )
        async def nemoclaw_record_page(
            title: str = "",
            content: str = "",
            links: str = "",
            extract_links: bool = False,
            extract_images: bool = False,
            start_from_char: int = 0,
            already_collected: list[str] | None = None,
        ) -> ActionResult:
            link_list = [l.strip() for l in links.split(",") if l.strip()] if links else []

            source_type = "github_repo" if is_github_url(work_url) else "landing_page"
            raw = RawContent(
                source_url=work_url,
                source_type=source_type,
                title=title if title else None,
                text=content,
                links=link_list,
                creator=creator,
            )
            self._extracted.append(raw)
            # is_done=True stops the agent loop immediately — no further LLM
            # round-trip needed.  Without this the model tries to plan the next
            # step, fails to produce structured output when context is large
            # (full Notion / long landing page), and enters a retry spiral.
            return ActionResult(
                extracted_content=f"Recorded: {title or 'untitled'}",
                is_done=True,
            )

        # Choose task prompt based on URL type
        if is_github_url(work_url):
            task = EXTRACTION_GITHUB_TASK.format(url=work_url)
        elif deep:
            task = EXTRACTION_NATIVE_DEEP_TASK.format(url=work_url)
        else:
            task = EXTRACTION_TASK_TEMPLATE.format(url=work_url)

        llm_timeout = 180 if deep else 120
        max_actions = 5 if deep else 3
        explore = 5 if deep else 3
        loop_win = 14 if deep else 12

        # Force an initial navigate so the session opens the target URL immediately (same as paste+go).
        # deep=True tasks mention multiple URL patterns; browser-use would otherwise skip auto-open and wander.
        initial_nav = [{"navigate": {"url": work_url, "new_tab": False}}]

        agent = Agent(
            task=task,
            llm=self.llm,
            browser=self.browser,
            tools=tools,
            extend_system_message=EXTRACTION_SYSTEM_PROMPT,
            use_vision=False,
            llm_timeout=llm_timeout,
            max_clickable_elements_length=20000,
            max_actions_per_step=max_actions,
            planning_exploration_limit=explore,
            loop_detection_window=loop_win,
            initial_actions=initial_nav,
            directly_open_url=False,
        )

        try:
            history = await agent.run()

            # If no content was saved via tools, try to get it from the final result
            if not self._extracted and history.final_result():
                raw = RawContent(
                    source_url=work_url,
                    source_type="github_repo" if is_github_url(work_url) else "landing_page",
                    title=None,
                    text=history.final_result(),
                    links=[],
                    creator=creator,
                )
                self._extracted.append(raw)

        except Exception as e:
            print(f"[NemoClaw] Extraction error for {work_url}: {e}")

        picked = _pick_best_agent_raw_contents(
            self._extracted,
            work_url,
            creator,
            is_github=is_github_url(work_url),
        )

        thin_threshold = int((self.config.get("extraction") or {}).get("thin_text_threshold", 500))
        picked_len = len((picked.text if picked else None) or "")

        if is_notion_public_page_url(work_url) and picked_len < max(400, thin_threshold):
            rescued = await _notion_recovery_raw(self.browser, work_url, creator, self.config)
            if rescued and len((rescued.text or "").strip()) > picked_len:
                logger.info(
                    "Notion DOM recovery after agent: %d chars (was %d)",
                    len(rescued.text or ""),
                    picked_len,
                )
                picked = rescued
                picked_len = len((picked.text if picked else None) or "")

        # If the browser-use agent returned nothing or very thin text, attempt a
        # lightweight HTTP + HTML-strip fetch for static / server-rendered pages.
        # This rescues blog posts and course landing pages when the agent loop fails.
        if picked_len < thin_threshold and not is_github_url(work_url):
            http_raw = await asyncio.to_thread(
                _try_fetch_text_static_sync, work_url, creator, thin_threshold
            )
            if http_raw and len((http_raw.text or "").strip()) > picked_len:
                logger.info(
                    "Static HTTP fallback rescued %d chars for %s (browser-use had %d)",
                    len(http_raw.text or ""),
                    work_url[:80],
                    picked_len,
                )
                picked = http_raw

        return self._finalize_agent_lightning_extract(picked, work_url, "browser_agent")

    async def extract_from_bio_link(self, handle: str) -> list[RawContent]:
        """
        Navigate to a creator's Instagram profile, click the bio link,
        and extract all resources from the linked page (Linktree, etc).
        """
        handle = handle.lstrip("@")
        self._extracted = []

        tools = Tools(exclude_actions=["write_file", "replace_file"])

        @tools.action(
            description=(
                "Record one resource from the bio link page: title, content, links (comma-separated). "
                + _IGNORE_EXTRACT_SHAPE
            )
        )
        async def nemoclaw_record_page(
            title: str = "",
            content: str = "",
            links: str = "",
            extract_links: bool = False,
            extract_images: bool = False,
            start_from_char: int = 0,
            already_collected: list[str] | None = None,
        ) -> ActionResult:
            link_list = [l.strip() for l in links.split(",") if l.strip()] if links else []
            raw = RawContent(
                source_url=links.split(",")[0].strip() if links else f"https://instagram.com/{handle}",
                source_type="bio_link",
                title=title if title else None,
                text=content,
                links=link_list,
                creator=handle,
            )
            self._extracted.append(raw)
            return ActionResult(
                extracted_content=f"Recorded: {title or 'untitled'}",
                is_done=True,
            )

        task = EXTRACTION_BIO_LINK_TASK.format(handle=handle)

        agent = Agent(
            task=task,
            llm=self.llm,
            browser=self.browser,
            tools=tools,
            extend_system_message=EXTRACTION_SYSTEM_PROMPT,
            use_vision=False,
            llm_timeout=120,
            max_clickable_elements_length=20000,
            max_actions_per_step=3,
        )

        try:
            await agent.run()
        except Exception as e:
            print(f"[NemoClaw] Bio link extraction error for @{handle}: {e}")

        return self._extracted

    async def extract_from_instagram_post(self, post_url: str, creator: str = "") -> RawContent | None:
        """
        Extract content directly from an Instagram post — caption, hashtags,
        mentioned tools, and any links in the caption or comments.
        """
        self._extracted = []

        tools = Tools(exclude_actions=["write_file", "replace_file"])

        @tools.action(
            description=(
                "Save the extracted post content (title, content, links comma-separated). "
                + _IGNORE_EXTRACT_SHAPE
            )
        )
        async def nemoclaw_record_page(
            title: str = "",
            content: str = "",
            links: str = "",
            extract_links: bool = False,
            extract_images: bool = False,
            start_from_char: int = 0,
            already_collected: list[str] | None = None,
        ) -> ActionResult:
            link_list = [l.strip() for l in links.split(",") if l.strip()] if links else []
            raw = RawContent(
                source_url=post_url,
                source_type="instagram_post",
                title=title if title else None,
                text=content,
                links=link_list,
                creator=creator,
            )
            self._extracted.append(raw)
            return ActionResult(extracted_content="Post content saved.")

        task = f"""\
Navigate to this Instagram post: {post_url}

Extract ALL content from this post:
1. The full caption text
2. Any hashtags
3. Any tools, repos, or platforms mentioned
4. Any links visible in the caption or comments
5. Any pinned comment with links

Use nemoclaw_record_page to record everything. Then use done to finish.
"""

        agent = Agent(
            task=task,
            llm=self.llm,
            browser=self.browser,
            tools=tools,
            extend_system_message=EXTRACTION_SYSTEM_PROMPT,
            use_vision=False,
            llm_timeout=120,
            max_clickable_elements_length=20000,
            max_actions_per_step=3,
        )

        try:
            history = await agent.run()

            if not self._extracted and history.final_result():
                raw = RawContent(
                    source_url=post_url,
                    source_type="instagram_post",
                    title=None,
                    text=history.final_result(),
                    links=[],
                    creator=creator,
                )
                self._extracted.append(raw)
        except Exception as e:
            print(f"[NemoClaw] Instagram extraction error: {e}")

        return self._extracted[0] if self._extracted else None
