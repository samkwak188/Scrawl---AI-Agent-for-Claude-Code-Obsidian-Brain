"""
NemoClaw Instagram Reels Agent

Full gated-content workflow:
  1. Extract caption from the reel (direct Playwright, no LLM)
  2. Detect gated pattern (comment keyword / DM / bio link)
  3. Login with ghost account
  4. Follow creator, comment keyword
  5. Poll DMs (desktop inbox to open thread) — read text / tap quick-reply / collect links on mobile web only
  6. Open every link collected from the DM
  7. Study linked content (Notion, PDF, GitHub, etc.)
  8. Combine everything into RawContent → analysis → .md file

Everything runs in ONE persistent browser session so cookies survive.
"""

from __future__ import annotations

import asyncio
import logging
import re
import sys
from collections import Counter
from typing import Any
from urllib.parse import urlparse, parse_qs, unquote

from playwright.async_api import async_playwright, Page

from browser_use import Agent, Tools, ActionResult

from nemoclaw.instagram_patterns import COMMENT_MINING_SKIP_WORDS, detect_gated_pattern
from nemoclaw.models import RawContent
from nemoclaw.utils import is_youtube_url, is_github_url
from nemoclaw.agents.prompts import (
    EXTRACTION_SYSTEM_PROMPT,
    REELS_EXTRACT_TASK,
)

logger = logging.getLogger("nemoclaw.reels")

# ── Pattern detection ────────────────────────────────────────────────────────

def is_instagram_reel(url: str) -> bool:
    return bool(re.search(r'instagram\.com/(reels?|p)/', url))


# ── Helpers ──────────────────────────────────────────────────────────────────

_GUIDE_DOMAINS = [
    'notion.so', 'notion.site', 'notionsite', 'gumroad.com',
    'ko-fi.com', 'beacons.ai', 'linktree.com', 'linktr.ee',
    'drive.google.com', 'docs.google.com', 'bit.ly', 't.co',
    'github.com', 'payhip.com', 'stan.store', 'carrd.co',
]

_IGNORE_DOMAINS = [
    'instagram.com', 'facebook.com', 'meta.com', 'about.meta.com',
    'help.instagram.com', 'transparency.meta.com', 'l.instagram.com',
    'accountscenter.instagram.com', 'meta.ai', 'threads.net',
    'threads.com', 'play.google.com', 'apps.apple.com', 'microsoft.com',
    'spotify.com', 'tiktok.com', 'twitter.com', 'x.com',
]


def _is_useful_link(url: str) -> bool:
    low = url.lower()
    return url.startswith('http') and not any(d in low for d in _IGNORE_DOMAINS)


def _find_guide_link(links: list[str]) -> str | None:
    for link in links:
        if not _is_useful_link(link):
            continue
        if any(d in link.lower() for d in _GUIDE_DOMAINS):
            return link
    for link in links:
        if _is_useful_link(link):
            return link
    return None


async def _resolve_redirects(urls: list[str], timeout: float = 10.0) -> list[str]:
    """
    Resolve l.instagram.com wrappers, bit.ly, t.co and other short-URL redirects
    to their final destination via HTTP HEAD requests (no browser needed).

    Returns a list of resolved URLs (preserving order, deduped).
    """
    import aiohttp

    resolved: list[str] = []
    seen: set[str] = set()

    async def _resolve_one(raw_url: str) -> str | None:
        # First: decode l.instagram.com?u=<encoded_url> without HTTP
        if "l.instagram.com" in raw_url:
            try:
                parsed = urlparse(raw_url)
                qs = parse_qs(parsed.query)
                if "u" in qs:
                    return unquote(qs["u"][0])
            except Exception:
                pass

        # HTTP HEAD follow for bit.ly, t.co, etc.
        try:
            async with aiohttp.ClientSession() as session:
                async with session.head(
                    raw_url,
                    allow_redirects=True,
                    timeout=aiohttp.ClientTimeout(total=timeout),
                    headers={"User-Agent": "Mozilla/5.0"},
                ) as resp:
                    final = str(resp.url)
                    if final != raw_url:
                        return final
        except Exception:
            pass
        return None

    for url in urls:
        final = await _resolve_one(url)
        target = final or url
        if target not in seen:
            seen.add(target)
            resolved.append(target)
        # Also keep the original if different
        if url not in seen:
            seen.add(url)

    return resolved


def _extract_handle_from_url(url: str) -> str:
    m = re.search(r'instagram\.com/([^/?#]+)', url)
    if m and m.group(1) not in ('reel', 'reels', 'p', 'stories', 'explore'):
        return m.group(1)
    return ""


# ── Shared page helpers ──────────────────────────────────────────────────────

async def _dismiss_popups(page: Page) -> None:
    for _ in range(3):
        for sel in ['[aria-label="Close"]', 'svg[aria-label="Close"]']:
            try:
                btn = page.locator(sel).first
                if await btn.is_visible(timeout=1500):
                    await btn.click()
                    await asyncio.sleep(1)
                    return
            except Exception:
                pass
        for txt in ["Not Now", "Not now"]:
            try:
                btn = page.get_by_text(txt, exact=True).first
                if await btn.is_visible(timeout=1500):
                    await btn.click()
                    await asyncio.sleep(1)
                    return
            except Exception:
                pass
        break


def _dm_thread_match_hints(profile_display_name: str, handle: str) -> list[str]:
    """Substrings to match inbox rows (IG lists by profile name, not @handle)."""
    hints: list[str] = []
    for raw in (profile_display_name or "").strip(),:
        low = raw.lower().strip()
        if low:
            hints.append(low)
            for part in re.split(r"\s+", low):
                if len(part) >= 3:
                    hints.append(part)
    h = (handle or "").lstrip("@").lower().strip()
    if h:
        hints.append(h)
    out: list[str] = []
    seen: set[str] = set()
    for x in hints:
        if x and x not in seen:
            seen.add(x)
            out.append(x)
    return out


async def _read_display_name_from_loaded_profile(page: Page, handle: str) -> str:
    """
    Read display name from the **current** profile tab (no navigation).

    Prefer ``<title>`` / ``og:title`` (``Display Name (@handle) • Instagram …``), then header spans.
    """
    h = handle.lstrip("@").lower().strip()
    if not h:
        return ""

    title = await page.title() or ""
    m = re.match(r"^(.+?)\s*\(@?" + re.escape(h) + r"\)", title, re.IGNORECASE)
    if m:
        name = m.group(1).strip()
        if name and name.lower() != h:
            return name

    og = await page.evaluate(
        """() => document.querySelector('meta[property="og:title"]')?.getAttribute('content') || ''"""
    )
    m2 = re.match(r"^(.+?)\s*\(@?" + re.escape(h) + r"\)", og or "", re.IGNORECASE)
    if m2:
        name = m2.group(1).strip()
        if name and name.lower() != h:
            return name

    name = await page.evaluate(
        """(handle) => {
          const h = handle.toLowerCase();
          const header = document.querySelector('header section') || document.querySelector('header');
          if (!header) return '';
          const spans = header.querySelectorAll('span');
          for (const s of spans) {
            const t = (s.innerText || '').trim().split('\\n')[0].trim();
            if (!t || t.length < 2 || t.length > 80) continue;
            if (t.startsWith('@')) continue;
            if (t.toLowerCase() === h) continue;
            if (/^(follow|following|message|edit|share|more|posts|followers|suggested)$/i.test(t)) continue;
            if (/^\\d/.test(t)) continue;
            return t;
          }
          return '';
        }""",
        h,
    )
    return (name or "").strip()


async def _click_follow_on_loaded_profile_page(page: Page) -> str:
    """
    On a loaded profile page, click Follow if shown.

    Returns ``clicked``, ``already`` (Following / Requested), or ``none``.
    """
    await _dismiss_popups(page)
    await asyncio.sleep(0.4)

    for label in ("Following", "Requested"):
        try:
            loc = page.get_by_role("button", name=re.compile(rf"^{label}$", re.I)).first
            if await loc.is_visible(timeout=2000):
                logger.info("[browser] Profile already in state %r — no Follow click needed.", label)
                return "already"
        except Exception:
            pass

    scopes = (
        page.locator("header"),
        page.locator("main"),
        page.locator("body"),
    )
    patterns = (
        re.compile(r"^(Follow|Follow back)$", re.I),
        re.compile(r"^Follow\s+\S", re.I),
    )
    for scope in scopes:
        for pat in patterns:
            for role in ("button",):
                try:
                    loc = scope.get_by_role(role, name=pat).first
                    if await loc.is_visible(timeout=2000):
                        await loc.scroll_into_view_if_needed()
                        await asyncio.sleep(0.25)
                        await loc.click(timeout=8000)
                        logger.info("[browser] Clicked Follow on profile page (%s).", pat.pattern)
                        return "clicked"
                except Exception:
                    continue
            try:
                div_fb = scope.locator('div[role="button"]').filter(
                    has_text=re.compile(r"^(Follow|Follow back)$", re.I)
                ).first
                if await div_fb.is_visible(timeout=2000):
                    await div_fb.scroll_into_view_if_needed()
                    await div_fb.click(timeout=8000)
                    logger.info("[browser] Clicked Follow (div[role=button]) on profile page.")
                    return "clicked"
            except Exception:
                pass

    try:
        st = await page.evaluate(
            r"""() => {
                const root = document.querySelector('header') || document.querySelector('main') || document.body;
                if (!root) return 'none';
                const nodes = root.querySelectorAll('button, [role="button"]');
                for (const b of nodes) {
                    const t = (b.innerText || '').trim().toLowerCase();
                    const al = (b.getAttribute('aria-label') || '').toLowerCase();
                    if (t === 'following' || t === 'requested' || al === 'following') return 'already';
                }
                for (const b of nodes) {
                    const t = (b.innerText || '').trim().toLowerCase();
                    const al = (b.getAttribute('aria-label') || '').toLowerCase();
                    if (t === 'follow' || t === 'follow back') { b.click(); return 'clicked'; }
                    if (al === 'follow' || al === 'follow back') { b.click(); return 'clicked'; }
                    if (al.startsWith('follow ') && !al.includes('following')) { b.click(); return 'clicked'; }
                }
                return 'none';
            }"""
        )
        if st == "clicked":
            logger.info("[browser] Clicked Follow on profile (JS scan).")
            return "clicked"
        if st == "already":
            return "already"
    except Exception:
        pass

    return "none"


async def _profile_follow_then_read_display_name(page: Page, handle: str) -> tuple[bool, str]:
    """
    Open ``/{handle}/``, follow if needed, read display name.

    Web Instagram often **does not** show Follow on the reel view (no ``<article>``); the profile
    page is where the Follow control lives.

    Returns ``(follow_ok, display_name)``. ``follow_ok`` is True if we clicked Follow or user was
    already Following / Requested.
    """
    h = handle.lstrip("@").strip()
    if not h:
        return False, ""

    profile_url = f"https://www.instagram.com/{h.lower()}/?hl=en"
    logger.info("[browser] Opening creator profile for Follow: %s", profile_url)
    try:
        await page.goto(profile_url, wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(2.8)
        await _dismiss_popups(page)
    except Exception as e:
        logger.warning("[browser] Could not open profile for follow: %s", e)
        return False, ""

    follow_state = await _click_follow_on_loaded_profile_page(page)
    follow_ok = follow_state in ("clicked", "already")
    if follow_state == "clicked":
        await asyncio.sleep(2.0)
    elif not follow_ok:
        logger.warning(
            "[browser] No Follow / Following control found on profile — "
            "account may be private, blocked, or layout changed."
        )

    display_name = await _read_display_name_from_loaded_profile(page, h)
    return follow_ok, display_name


async def _fetch_display_name_from_profile(page: Page, handle: str) -> str:
    """
    Navigate to the creator's profile page and read their display name.

    Instagram's profile page title is always:
        "Display Name (@handle) • Instagram photos and videos"
    This is the ONLY reliable way to get the display name. Never try to
    scrape it from the reel page — that DOM is full of other people's names.

    Returns the display name, or '' on failure.
    """
    h = handle.lstrip("@").lower().strip()
    if not h:
        return ""

    try:
        await page.goto(
            f"https://www.instagram.com/{h}/?hl=en",
            wait_until="domcontentloaded",
            timeout=30000,
        )
        await asyncio.sleep(3)
        return await _read_display_name_from_loaded_profile(page, h)

    except Exception as e:
        logger.warning(f"Failed to fetch display name from profile page: {e}")
        return ""


async def _dm_click_primary_tab_if_present(page: Page) -> None:
    """Gated / bot DMs usually appear under Primary, not General."""
    try:
        tab = page.get_by_role("tab", name=re.compile(r"Primary", re.I))
        if await tab.count() > 0 and await tab.first.is_visible(timeout=2500):
            await tab.first.click()
            await asyncio.sleep(1.2)
    except Exception:
        pass


async def _dm_open_top_thread(
    page: Page,
    profile_display_name: str,
    handle: str,
) -> str | None:
    """
    Open the DM thread for this creator. Instagram lists threads by profile display name
    (the name set in Settings → Account), not @username. We rank sidebar rows by how well
    they match that name (full string + name tokens), with @handle as a weaker fallback.
    """
    hints = _dm_thread_match_hints(profile_display_name, handle)

    clicked = await page.evaluate(
        """(hints) => {
          const vw = window.innerWidth;
          const vh = window.innerHeight;
          function inSidebar(r) {
            return r.width >= 16 && r.height >= 10 && r.top > 64 && r.top < vh - 20
              && r.left < vw * 0.58;
          }
          function matchScore(blob) {
            const b = (blob || '').toLowerCase();
            let s = 0;
            for (const h of hints) {
              if (!h || h.length < 2) continue;
              if (b.includes(h)) s = Math.max(s, h.length);
            }
            return s;
          }
          const reThread = /\\/direct\\/t\\/(\\d+)/;
          const anchors = Array.from(document.querySelectorAll('a[href*="/direct/t/"]'));
          const scored = [];
          for (const a of anchors) {
            const href = a.getAttribute('href') || '';
            if (!reThread.test(href)) continue;
            const r = a.getBoundingClientRect();
            if (!inSidebar(r)) continue;
            const blob = (a.innerText || '') + ' ' + (a.getAttribute('aria-label') || '');
            scored.push({ a, href, top: r.top, score: matchScore(blob) });
          }
          scored.sort((x, y) => {
            if (y.score !== x.score) return y.score - x.score;
            return x.top - y.top;
          });
          if (scored.length) {
            const pick = scored[0];
            pick.a.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, view: window }));
            return pick.href;
          }
          const buttons = Array.from(document.querySelectorAll('div[role="button"]'));
          const rows = buttons
            .map((div) => ({ div, r: div.getBoundingClientRect(), t: (div.innerText || '').trim() }))
            .filter(({ r, t }) => inSidebar(r) && r.height >= 40 && t.length > 2)
            .map((row) => ({ ...row, score: matchScore(row.t) }))
            .sort((a, b) => {
              if (b.score !== a.score) return b.score - a.score;
              return a.r.top - b.r.top;
            });
          for (const { div, t } of rows.slice(0, 16)) {
            const low = t.toLowerCase();
            if (/^note\\b/i.test(low) && t.length < 120) continue;
            if (low.includes('search') && t.length < 40) continue;
            div.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, view: window }));
            return 'row:' + t.slice(0, 80);
          }
          return null;
        }""",
        hints,
    )
    return clicked if clicked else None


async def _dm_wait_thread_opened(page: Page, timeout_ms: int = 20000) -> bool:
    """Wait until the thread composer is visible (proves right pane loaded)."""
    try:
        await page.wait_for_function(
            """() => {
              const ta = document.querySelector(
                'textarea[placeholder*="essage" i], textarea[aria-label*="Message" i]'
              );
              if (!ta) return false;
              const r = ta.getBoundingClientRect();
              return r.width > 40 && r.height > 8;
            }""",
            timeout=timeout_ms,
        )
        return True
    except Exception:
        pass
    try:
        loc = page.locator(
            'textarea[placeholder*="essage" i], textarea[aria-label*="Message" i]'
        ).first
        await loc.wait_for(state="visible", timeout=8000)
        return True
    except Exception:
        return False


async def _dm_extract_thread_text_and_links(page: Page) -> tuple[str, list[str]]:
    """
    Grab DM copy + links from the open thread. Tuned for mobile web: rows may use ellipsis
    in innerText while textContent or aria-label still holds the full message / CTA label.
    """
    data = await page.evaluate(
        r"""() => {
          const ta = document.querySelector(
            'textarea[placeholder*="essage" i], textarea[aria-label*="Message" i]'
          );
          let scope = document.body;
          if (ta) {
            let el = ta.parentElement;
            for (let i = 0; i < 18 && el; i++) {
              const rows = el.querySelectorAll('[role="row"], div[dir="auto"]');
              if (rows.length >= 1) {
                scope = el;
                break;
              }
              el = el.parentElement;
            }
          }
          const norm = (s) => (s || '').replace(/\s+/g, ' ').trim();
          const seen = new Set();
          const texts = [];
          const add = (t) => {
            t = norm(t);
            if (t.length < 2 || seen.has(t)) return;
            seen.add(t);
            texts.push(t);
          };
          scope.querySelectorAll('[role="row"]').forEach((row) => {
            const al = norm(row.getAttribute('aria-label'));
            const extras = [];
            row.querySelectorAll('[title], [aria-label]').forEach((el) => {
              const v = norm(el.getAttribute('title') || el.getAttribute('aria-label'));
              if (v.length > 4) extras.push(v);
            });
            const it = norm(row.innerText);
            const tc = norm(row.textContent);
            const pool = [al, ...extras, tc, it].filter(Boolean);
            if (!pool.length) return;
            const best = pool.reduce((a, b) => (b.length > a.length ? b : a), '');
            if (best.length > 1) add(best);
          });
          scope.querySelectorAll('[role="row"] span, [role="row"] div[dir="auto"], a[href]').forEach((el) => {
            if (el.tagName === 'A') {
              const t = norm(el.innerText);
              if (t) add(t);
              return;
            }
            add(el.innerText);
          });
          const links = new Set();
          scope.querySelectorAll('a[href]').forEach((a) => {
            const h = a.href;
            if (!h || !h.startsWith('http')) return;
            if (h.includes('instagram.com/direct') || h.includes('instagram.com/accounts')) return;
            links.add(h);
          });
          let bulk = texts.join('\n');
          if (bulk.length < 40 && scope !== document.body) {
            const snap = norm(scope.innerText);
            if (snap.length > bulk.length) bulk = snap.slice(0, 20000);
          }
          return { text: bulk, links: [...links] };
        }"""
    )
    if not data:
        return "", []
    return (data.get("text") or "").strip(), list(data.get("links") or [])


async def _dm_collect_structural_links(page: Page) -> list[str]:
    """URLs in anchors and data-* attributes (desktop often hides cards but may leave hrefs)."""
    raw = await page.evaluate(
        r"""() => {
          const ta = document.querySelector(
            'textarea[placeholder*="essage" i], textarea[aria-label*="Message" i]'
          );
          let root = document.body;
          if (ta) {
            let el = ta.parentElement;
            for (let i = 0; i < 18 && el; i++) {
              if (el.querySelectorAll('[role="row"]').length) { root = el; break; }
              el = el.parentElement;
            }
          }
          const s = new Set();
          const bad = (h) =>
            !h || !h.startsWith('http')
            || h.includes('instagram.com/direct')
            || h.includes('instagram.com/accounts');
          const add = (h) => { if (!bad(h)) s.add(h); };
          root.querySelectorAll('a[href]').forEach((a) => add(a.href));
          root.querySelectorAll('*').forEach((el) => {
            for (const attr of ['href', 'data-href', 'data-url', 'data-uri', 'data-link']) {
              const v = el.getAttribute(attr);
              if (v && /^https?:\/\//i.test(v)) add(v);
            }
          });
          return [...s];
        }"""
    )
    return list(raw or [])


async def _dm_try_quick_reply_clicks(page: Page) -> None:
    """
    Tap quick-reply / CTA buttons that influencer DM bots send.
    Mobile web renders more of these than desktop. Common labels:
      "Send link", "Get link", "Link", "Tap here", "Download",
      "Yes", "Get it", "Send", "Tutorial", "Free guide", "Start"
    """
    patterns = [
        re.compile(r"send\s*link", re.I),
        re.compile(r"get\s+link", re.I),
        re.compile(r"get\s+it", re.I),
        re.compile(r"^link$", re.I),
        re.compile(r"tap\s+here", re.I),
        re.compile(r"click\s+here", re.I),
        re.compile(r"download", re.I),
        re.compile(r"^yes$", re.I),
        re.compile(r"^yes\s*please", re.I),
        re.compile(r"free\s+guide", re.I),
        re.compile(r"^send$", re.I),
        re.compile(r"^start$", re.I),
        re.compile(r"tutorial", re.I),
        re.compile(r"get\s+access", re.I),
        re.compile(r"claim", re.I),
        re.compile(r"grab", re.I),
    ]
    for pat in patterns:
        try:
            loc = page.get_by_role("button", name=pat)
            if await loc.count() > 0:
                btn = loc.first
                if await btn.is_visible(timeout=1200):
                    logger.info(f"[5/7] Tapping quick-reply button: {pat.pattern!r}")
                    await btn.click()
                    await asyncio.sleep(3)
                    return
        except Exception:
            continue

    # Fallback: match div[role=button] with common CTA text
    try:
        for txt in ("Send link", "GET LINK", "Link", "Tap to get", "Yes",
                     "Get it", "Send", "Free guide", "Start", "Get access",
                     "Tutorial", "Download", "Claim"):
            div = page.locator(f'div[role="button"]:has-text("{txt}")').first
            if await div.is_visible(timeout=800):
                logger.info(f"[5/7] Tapping CTA div: {txt!r}")
                await div.click()
                await asyncio.sleep(3)
                return
    except Exception:
        pass


async def _dm_mobile_scroll_thread_to_end(page: Page) -> None:
    """Scroll every likely message list container so lazy-loaded bubbles / CTAs mount."""
    for _ in range(7):
        await page.evaluate(
            r"""() => {
              const ta = document.querySelector(
                'textarea[placeholder*="essage" i], textarea[aria-label*="Message" i]'
              );
              let p = ta ? ta.parentElement : document.body;
              for (let i = 0; i < 30 && p; i++) {
                const st = getComputedStyle(p);
                const oy = st.overflowY;
                if ((oy === 'scroll' || oy === 'auto') && p.scrollHeight > p.clientHeight + 16) {
                  p.scrollTop = p.scrollHeight;
                }
                p = p.parentElement;
              }
              document.querySelectorAll('main, [role="main"], article').forEach((m) => {
                try {
                  m.scrollTop = m.scrollHeight;
                } catch (e) {}
              });
              window.scrollTo(0, document.documentElement.scrollHeight);
            }"""
        )
        await asyncio.sleep(0.4)


async def _dm_mobile_tap_expand_truncated(page: Page) -> None:
    """Desktop truncates with '…'; mobile web often needs an explicit 'more' / 'See more' tap."""
    patterns = [
        re.compile(r"see\s+more", re.I),
        re.compile(r"read\s+more", re.I),
        re.compile(r"show\s+more", re.I),
        re.compile(r"^more$", re.I),
    ]
    for pat in patterns:
        for role in ("button", "link"):
            try:
                loc = page.get_by_role(role, name=pat)
                if await loc.count() > 0:
                    el = loc.first
                    if await el.is_visible(timeout=700):
                        await el.click()
                        await asyncio.sleep(1.0)
                        return
            except Exception:
                continue
    try:
        sp = page.locator("span").filter(has_text=re.compile(r"^\s*more\s*$", re.I)).first
        if await sp.is_visible(timeout=500):
            await sp.click()
            await asyncio.sleep(1.0)
    except Exception:
        pass


async def _dm_mobile_thread_snapshot(
    browser: Any,
    playwright_inst: Any,
    desktop_context: Any,
    thread_url: str,
) -> tuple[str, list[str]]:
    """
    Open /direct/t/... in a mobile device profile (viewport + UA) with the same cookies.

    DM quick-reply buttons and attachment CTAs are used heavily by creators but are
    omitted or non-functional on desktop web; this path is the sole place we scrape
    DM text, tap CTAs, and collect outbound links.

    Improvement strategy:
      - Use networkidle to let lazy-loaded bubbles / card UIs fully mount
      - More scroll rounds (10 instead of 7) with longer settle times
      - Three full harvest passes (initial → quick-reply tap → second tap)
      - Resolve l.instagram.com / bit.ly / t.co redirects via HTTP HEAD
      - Diagnostic logging with DOM element counts when zero links found
    """
    if "/direct/t/" not in thread_url:
        return "", []

    state = await desktop_context.storage_state()
    device = playwright_inst.devices["iPhone 14 Pro Max"]
    mctx = await browser.new_context(
        **device,
        locale="en-US",
        timezone_id="America/New_York",
        storage_state=state,
    )
    await mctx.add_init_script("Object.defineProperty(navigator,'webdriver',{get:()=>undefined})")
    mpage = await mctx.new_page()
    try:
        u = thread_url.split("#")[0]
        u = u + ("&hl=en" if "?" in u else "?hl=en") if "hl=" not in u else u
        logger.info("[5/7] Mobile web DM: loading thread (iPhone 14 Pro Max profile)...")

        # networkidle: wait for all XHR/fetch requests to settle (card UIs load via async fetch)
        try:
            await mpage.goto(u, wait_until="networkidle", timeout=60000)
        except Exception:
            # Fallback if networkidle times out (busy pages)
            await mpage.goto(u, wait_until="domcontentloaded", timeout=45000)
        await asyncio.sleep(6)
        await _dismiss_popups(mpage)

        # Extra wait for lazy-mounted React components (Instagram's DM thread UI)
        await asyncio.sleep(3)

        # More aggressive scroll: 5 full rounds with expand-truncated interleaved
        for i in range(5):
            await _dm_mobile_scroll_thread_to_end(mpage)
            if i % 2 == 1:
                await _dm_mobile_tap_expand_truncated(mpage)
            await asyncio.sleep(0.8)

        async def _harvest() -> tuple[str, list[str]]:
            tx, lk = await _dm_extract_thread_text_and_links(mpage)
            lk = list(dict.fromkeys([*lk, *await _dm_collect_structural_links(mpage)]))
            # Collect l.instagram.com wrapper links explicitly
            igx = await mpage.evaluate(
                r"""() => {
                  const s = new Set();
                  document.querySelectorAll('a[href*="l.instagram.com"]').forEach((a) => {
                    if (a.href && a.href.startsWith('http')) s.add(a.href);
                  });
                  return [...s];
                }"""
            )
            if igx:
                lk = list(dict.fromkeys([*lk, *igx]))
            return tx or "", lk

        # ── Pass 1: initial harvest before any clicks ──
        text, links = await _harvest()
        logger.info(f"[5/7] Mobile pass 1: {len(text)} chars, {len(links)} link(s)")

        # ── Pass 2: tap quick-reply buttons, re-scroll, re-harvest ──
        await _dm_try_quick_reply_clicks(mpage)
        await asyncio.sleep(3)
        await _dm_mobile_scroll_thread_to_end(mpage)
        await _dm_mobile_tap_expand_truncated(mpage)
        t2, l2 = await _harvest()
        if t2:
            text = f"{text}\n{t2}".strip() if text else t2
        links = list(dict.fromkeys([*links, *l2]))
        logger.info(f"[5/7] Mobile pass 2: {len(text)} chars, {len(links)} link(s)")

        # ── Pass 3: second tap attempt (some bots send CTA only after first interaction) ──
        await _dm_try_quick_reply_clicks(mpage)
        await asyncio.sleep(3)
        await _dm_mobile_scroll_thread_to_end(mpage)
        await _dm_mobile_tap_expand_truncated(mpage)
        t3, l3 = await _harvest()
        if t3:
            text = f"{text}\n{t3}".strip() if text else t3
        links = list(dict.fromkeys([*links, *l3]))

        # ── Resolve redirects: l.instagram.com?u=, bit.ly, t.co → final URL ──
        if links:
            redirect_candidates = [
                l for l in links
                if any(d in l.lower() for d in ["l.instagram.com", "bit.ly", "t.co/", "tinyurl.com", "rb.gy"])
            ]
            if redirect_candidates:
                logger.info(f"[5/7] Resolving {len(redirect_candidates)} redirect link(s)...")
                resolved = await _resolve_redirects(redirect_candidates)
                links = list(dict.fromkeys([*links, *resolved]))

        # ── Diagnostic: if zero links, log DOM stats to help debug ──
        if not links:
            diag = await mpage.evaluate(
                r"""() => {
                  const rows = document.querySelectorAll('[role="row"]').length;
                  const anchors = document.querySelectorAll('a[href]').length;
                  const btns = document.querySelectorAll('[role="button"]').length;
                  const imgs = document.querySelectorAll('img').length;
                  const bodyLen = (document.body.innerText || '').length;
                  return { rows, anchors, btns, imgs, bodyLen };
                }"""
            )
            logger.warning(
                f"[5/7] ZERO links in mobile DM thread. DOM stats: "
                f"rows={diag.get('rows',0)}, anchors={diag.get('anchors',0)}, "
                f"buttons={diag.get('btns',0)}, images={diag.get('imgs',0)}, "
                f"bodyTextLen={diag.get('bodyLen',0)}. "
                f"This may mean the creator uses native-app-only card templates."
            )

        if text or links:
            logger.info(f"[5/7] Mobile web DM final: {len(text)} chars, {len(links)} link(s)")
        return text or "", links
    except Exception as e:
        logger.warning(f"[5/7] Mobile DM thread load failed: {e}")
        return "", []
    finally:
        try:
            await mctx.close()
        except Exception:
            pass


async def _scrape_page_content(page: Page) -> tuple[str, list[str]]:
    """Return (text_body, links) from the currently loaded page."""
    await asyncio.sleep(2)

    # Scroll to load lazy content
    for _ in range(3):
        await page.evaluate("window.scrollBy(0, 600)")
        await asyncio.sleep(0.8)

    text = await page.evaluate(r"""
        () => {
            const seen = new Set();
            const out = [];
            for (const el of document.querySelectorAll(
                'article, main, .content, .post-body, .notion-page-content, '
                + '.page-body, .notion-text-block, '
                + 'h1, h2, h3, h4, p, li, pre, code, td, th, blockquote, '
                + 'div[data-block-id]'
            )) {
                const t = el.innerText?.trim();
                if (t && t.length > 4 && !seen.has(t)) {
                    seen.add(t);
                    out.push(t);
                }
            }
            if (out.length < 5) {
                for (const el of document.querySelectorAll('body *')) {
                    const t = el.innerText?.trim();
                    if (t && t.length > 20 && !seen.has(t)) {
                        seen.add(t);
                        out.push(t);
                    }
                }
            }
            return out.slice(0, 200).join('\n');
        }
    """)

    links = await page.evaluate(r"""
        () => {
            const s = new Set();
            document.querySelectorAll('a[href]').forEach(a => {
                if (a.href && a.href.startsWith('http')) s.add(a.href);
            });
            return [...s];
        }
    """)

    return text or "", links or []


# ── Caption extraction (public, no login) ────────────────────────────────────

async def _direct_extract_caption(url: str) -> RawContent | None:
    pw = None
    browser = None
    try:
        pw = await async_playwright().start()
        browser = await pw.chromium.launch(headless=False)
        context = await browser.new_context(
            user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            viewport={"width": 1280, "height": 900},
        )
        page = await context.new_page()
        await page.goto(url, wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(3)

        await _dismiss_popups(page)

        # Expand caption
        for sel in ['span:has-text("more")', 'button:has-text("more")']:
            try:
                m = page.locator(sel).first
                if await m.is_visible(timeout=1500):
                    await m.click()
                    await asyncio.sleep(1)
                    break
            except Exception:
                pass

        # Pull caption text
        caption = ""
        try:
            spans = await page.locator('article span[dir="auto"]').all()
            parts = []
            for s in spans:
                t = (await s.inner_text()).strip()
                if t and len(t) > 5:
                    parts.append(t)
            if parts:
                caption = "\n".join(parts)
        except Exception:
            pass

        if not caption or len(caption) < 15:
            try:
                meta = await page.locator('meta[property="og:description"]').get_attribute("content")
                if meta and len(meta) > len(caption):
                    caption = meta
            except Exception:
                pass

        if not caption or len(caption) < 15:
            try:
                caption = await page.evaluate(r"""
                    () => {
                        const out = [];
                        for (const s of document.querySelectorAll('span')) {
                            const t = s.innerText?.trim();
                            if (t && t.length > 15
                                && !t.includes('Log in') && !t.includes('Sign up')
                                && !t.includes('Cookie'))
                                out.push(t);
                        }
                        return out.slice(0, 20).join('\n');
                    }
                """) or ""
            except Exception:
                pass

        # Creator handle
        handle = ""
        try:
            handle = await page.evaluate(r"""
                () => {
                    for (const a of document.querySelectorAll('a[href]')) {
                        const h = a.getAttribute('href');
                        if (h && /^\/[a-zA-Z0-9_.]+\/$/.test(h)
                            && !/\/(reel|p|stories|explore)/.test(h))
                            return h.replace(/\//g, '');
                    }
                    return '';
                }
            """) or ""
        except Exception:
            pass
        if not handle:
            try:
                title = await page.title()
                m = re.search(r'@(\w+)', title)
                if m:
                    handle = m.group(1)
            except Exception:
                pass

        if not caption or len(caption.strip()) < 10:
            return None

        return RawContent(
            source_url=url,
            source_type="instagram_reel",
            title=caption[:80].split('\n')[0].strip(),
            text=caption.strip(),
            links=[],
            creator=handle,
        )
    except Exception as e:
        logger.error(f"Caption extraction failed: {e}")
        return None
    finally:
        for obj in [browser]:
            try:
                if obj: await obj.close()
            except Exception:
                pass
        if pw:
            try: await pw.stop()
            except Exception: pass


# Profile path segments that must never be treated as reel author handles.
_IG_RESERVED_PROFILE_SEGMENTS = frozenset(
    {
        "reel",
        "reels",
        "p",
        "stories",
        "explore",
        "accounts",
        "direct",
        "legal",
        "about",
        "blog",
        "api",
        "nametag",
        "popular",
        "directory",
    }
)


def _viewer_ig_handle(username: str) -> str:
    return (username or "").strip().lstrip("@").lower()


def _is_plausible_ig_username(u: str, viewer_l: str) -> bool:
    if not u or len(u) > 30:
        return False
    ul = u.lower()
    if ul in _IG_RESERVED_PROFILE_SEGMENTS or ul == viewer_l or ul == "instagram":
        return False
    return bool(re.match(r"^[A-Za-z0-9._]+$", u))


async def _extract_reel_owner_username_from_page_html(page: Page, viewer_username: str) -> str:
    """
    Instagram embeds the reel/media owner in large JSON blobs inside ``<script>`` tags.
    This is more reliable than the first profile ``<a>`` in the DOM (sidebars / suggestions).
    """
    viewer_l = _viewer_ig_handle(viewer_username)
    try:
        html = await page.content()
    except Exception:
        return ""
    if len(html) < 800:
        return ""

    tight = [
        # Common GraphQL / relay shapes
        r'"owner"\s*:\s*\{[^{}]*(?:\{[^{}]*\}[^{}]*)*"username"\s*:\s*"([A-Za-z0-9._]+)"',
        r'"user"\s*:\s*\{\s*"pk"\s*:\s*"[0-9]+"\s*,\s*"username"\s*:\s*"([A-Za-z0-9._]+)"',
        r'"username"\s*:\s*"([A-Za-z0-9._]+)"\s*,\s*"profile_pic_url"',
    ]
    for pat in tight:
        m = re.search(pat, html, re.DOTALL)
        if m and _is_plausible_ig_username(m.group(1), viewer_l):
            return m.group(1)

    for anchor in ('"shortcode_media"', '"xdt_shortcode_media"', '"clips_media"', '"clip":'):
        idx = html.find(anchor)
        if idx == -1:
            continue
        chunk = html[idx : idx + 250000]
        owner_idx = chunk.find('"owner"')
        search_region = chunk[:80000] if owner_idx == -1 else chunk[max(0, owner_idx - 2000) : owner_idx + 12000]
        for m in re.finditer(r'"username"\s*:\s*"([A-Za-z0-9._]+)"', search_region):
            u = m.group(1)
            if _is_plausible_ig_username(u, viewer_l):
                return u
    return ""


def _extract_handle_from_caption_author_hint(text: str) -> str:
    """Best-effort author @handle from caption / chrome copy (mirrors instagram_native patterns)."""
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


async def _extract_reel_author_handle_from_page(page: Page, viewer_username: str, caption_text: str = "") -> str:
    """
    Resolve the **reel poster** handle on a logged-in desktop reel view.

    Prefer embedded JSON (see :func:`_extract_reel_owner_username_from_page_html`), then
    ``article`` / ``main`` profile links excluding the ghost viewer.
    """
    viewer = _viewer_ig_handle(viewer_username)

    from_html = await _extract_reel_owner_username_from_page_html(page, viewer_username)
    if from_html:
        return from_html.strip().lstrip("@")

    try:
        handle = await page.evaluate(
            r"""([viewerLower, reservedList]) => {
                const RESERVED = new Set(reservedList);
                const v = (viewerLower || '').toLowerCase();
                const roots = [];
                const art = document.querySelector('article');
                if (art) roots.push(art);
                const main = document.querySelector('main');
                if (main && !roots.includes(main)) roots.push(main);
                if (roots.length === 0) roots.push(document.body);
                for (const root of roots) {
                    const links = root.querySelectorAll('a[href]');
                    for (const a of links) {
                        const href = a.getAttribute('href') || '';
                        const m = href.match(/^\/([A-Za-z0-9_.]+)\/?(?:\?.*)?$/);
                        if (!m) continue;
                        const u = m[1].toLowerCase();
                        if (RESERVED.has(u) || u === v) continue;
                        return m[1];
                    }
                }
                return '';
            }""",
            [viewer, sorted(_IG_RESERVED_PROFILE_SEGMENTS)],
        )
        if isinstance(handle, str) and handle.strip():
            h = handle.strip().lstrip("@")
            if _viewer_ig_handle(h) != viewer:
                return h
    except Exception:
        pass

    for meta_sel, attr in (
        ('meta[property="og:title"]', "content"),
        ('meta[name="twitter:title"]', "content"),
    ):
        try:
            raw = await page.locator(meta_sel).first.get_attribute(attr)
            if raw:
                m = re.search(r"@([A-Za-z0-9_.]+)", raw)
                if m:
                    cand = m.group(1).strip()
                    if cand and _viewer_ig_handle(cand) != viewer:
                        return cand
        except Exception:
            pass

    from_caption = _extract_handle_from_caption_author_hint(caption_text)
    if from_caption and _viewer_ig_handle(from_caption) != viewer:
        return from_caption.lstrip("@")

    return ""


def _sanitize_hybrid_engage_keyword(
    value: str | None,
    fallback: str = "GUIDE",
    *,
    uppercase_fallback: bool = False,
) -> str:
    """
    Strip unsafe chars; **preserve casing** for non-empty values (DM bots often require exact text).

    Only the empty → config fallback path uses ``uppercase_fallback`` (legacy GUIDE-style defaults).
    """
    cleaned = re.sub(r"[^A-Za-z0-9_\-\s]", " ", str(value or ""))
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if cleaned:
        return cleaned
    fb = re.sub(r"[^A-Za-z0-9_\-\s]", " ", str(fallback or "GUIDE"))
    fb = re.sub(r"\s+", " ", fb).strip() or "GUIDE"
    return fb.upper() if uppercase_fallback else fb


async def _extract_reel_caption_rawcontent(
    page: Page,
    source_url: str,
    *,
    viewer_username: str | None = None,
) -> RawContent | None:
    """
    Read caption + **reel author** handle from the current page (reel URL, typically logged in).

    ``viewer_username`` is the ghost account logging in; it is excluded so nav links are not
    mistaken for the influencer who posted the reel.
    """
    await asyncio.sleep(2)
    await _dismiss_popups(page)

    for sel in ['span:has-text("more")', 'button:has-text("more")']:
        try:
            m = page.locator(sel).first
            if await m.is_visible(timeout=1500):
                await m.click()
                await asyncio.sleep(1)
                break
        except Exception:
            pass

    caption = ""
    try:
        spans = await page.locator('article span[dir="auto"]').all()
        parts = []
        for s in spans:
            t = (await s.inner_text()).strip()
            if t and len(t) > 5:
                parts.append(t)
        if parts:
            caption = "\n".join(parts)
    except Exception:
        pass

    if not caption or len(caption) < 15:
        try:
            meta = await page.locator('meta[property="og:description"]').get_attribute("content")
            if meta and len(meta) > len(caption):
                caption = meta
        except Exception:
            pass

    if not caption or len(caption) < 15:
        try:
            caption = await page.evaluate(r"""
                () => {
                    const out = [];
                    for (const s of document.querySelectorAll('span')) {
                        const t = s.innerText?.trim();
                        if (t && t.length > 15
                            && !t.includes('Log in') && !t.includes('Sign up')
                            && !t.includes('Cookie'))
                            out.push(t);
                    }
                    return out.slice(0, 20).join('\n');
                }
            """) or ""
        except Exception:
            pass

    viewer = viewer_username if viewer_username is not None else ""
    handle = await _extract_reel_author_handle_from_page(page, viewer, caption)
    if not handle:
        try:
            title = await page.title()
            m = re.search(r"@(\w+)", title)
            if m:
                cand = m.group(1)
                if _viewer_ig_handle(cand) != _viewer_ig_handle(viewer):
                    handle = cand
        except Exception:
            pass

    if not caption or len(caption.strip()) < 10:
        return None

    return RawContent(
        source_url=source_url,
        source_type="instagram_reel",
        title=caption[:80].split("\n")[0].strip(),
        text=caption.strip(),
        links=[],
        creator=handle,
    )


async def _reel_page_follow_poster(
    page: Page,
    viewer_username: str,
    *,
    author_handle_hint: str = "",
) -> bool:
    """
    Click **Follow** for the reel poster only (``article``-scoped DOM walk + fallbacks).

    Instagram often uses ``div[role="button"]`` (not ``<button>``). We anchor from ``/<handle>/``
    links inside the reel card, exclude the ghost viewer, and prefer ``author_handle_hint``
    (typically from embedded JSON).
    """
    result_follow = False
    viewer = _viewer_ig_handle(viewer_username)
    hint = (author_handle_hint or "").strip().lstrip("@")
    reserved = sorted(_IG_RESERVED_PROFILE_SEGMENTS)

    logger.info("[browser] Follow step: locating poster row inside <article> (not sidebar)...")
    try:
        await page.locator("article").first.wait_for(state="visible", timeout=20000)
    except Exception:
        pass
    try:
        await page.evaluate(
            """() => {
                const a = document.querySelector('article');
                if (a) a.scrollIntoView({ block: 'center', inline: 'nearest', behavior: 'instant' });
            }"""
        )
        await asyncio.sleep(0.5)
    except Exception:
        pass

    ev: dict[str, Any] = {}
    try:
        ev = await page.evaluate(
            r"""([viewerLower, reservedList, preferredHandle]) => {
                const R = new Set(reservedList);
                const v = (viewerLower || '').toLowerCase();
                const preferred = (preferredHandle || '').toLowerCase().replace(/^@/, '');
                const art = document.querySelector('article');
                if (!art) return { ok: false, handle: '', detail: 'no_article' };

                function ctrlState(el) {
                    const txt = (el.innerText || '').trim().toLowerCase().replace(/\s+/g, ' ').trim();
                    const al = (el.getAttribute('aria-label') || '').trim().toLowerCase();
                    const blob = (txt + ' ' + al).trim();
                    if (txt === 'follow' || txt === 'follow back') return 'click';
                    if (txt === 'following' || txt === 'requested') return 'already';
                    if (al === 'follow' || al === 'follow back') return 'click';
                    if (al === 'following' || al === 'requested') return 'already';
                    // e.g. aria-label "Follow someuser" or "Follow back"
                    if (al.startsWith('follow ') && !al.includes('following') && !al.includes('followers')) {
                        return 'click';
                    }
                    if (blob === 'follow' || blob.startsWith('follow ')) {
                        if (!blob.includes('following') && !blob.includes('followers')) return 'click';
                    }
                    return '';
                }

                function walkFromAnchor(a, handle) {
                    let cur = a;
                    for (let depth = 0; depth < 16 && cur; depth++) {
                        const scope = cur.parentElement;
                        if (!scope) break;
                        const btns = scope.querySelectorAll('button, [role="button"]');
                        for (const b of btns) {
                            const cs = ctrlState(b);
                            if (cs === 'click') {
                                b.scrollIntoView({ block: 'center', inline: 'nearest', behavior: 'instant' });
                                b.click();
                                return { ok: true, handle, detail: 'clicked_follow' };
                            }
                            if (cs === 'already') {
                                return { ok: true, handle, detail: 'already_following' };
                            }
                        }
                        cur = scope;
                    }
                    return { ok: false, handle, detail: 'no_control_near_anchor' };
                }

                const links = [...art.querySelectorAll('a[href^="/"]')];
                const cands = [];
                for (const a of links) {
                    const href = a.getAttribute('href') || '';
                    const m = href.match(/^\/([A-Za-z0-9_.]+)\/?(?:\?.*)?$/);
                    if (!m) continue;
                    const u = m[1].toLowerCase();
                    if (u === v || R.has(u)) continue;
                    const r = a.getBoundingClientRect();
                    if (r.width < 2 || r.height < 2) continue;
                    cands.push({ handle: m[1], el: a, top: r.top });
                }
                cands.sort((a, b) => a.top - b.top);
                let ordered = cands;
                if (preferred && cands.some(c => c.handle.toLowerCase() === preferred)) {
                    ordered = [
                        ...cands.filter(c => c.handle.toLowerCase() === preferred),
                        ...cands.filter(c => c.handle.toLowerCase() !== preferred),
                    ];
                }
                for (const { handle, el } of ordered) {
                    const res = walkFromAnchor(el, handle);
                    if (res.ok) return res;
                }
                return { ok: false, handle: '', detail: 'exhausted_article_anchors' };
            }""",
            [viewer, reserved, hint],
        )
    except Exception as e:
        logger.warning(f"[browser] Follow (in-article DOM walk) failed: {e}")
        ev = {"ok": False, "handle": "", "detail": "exception"}

    if isinstance(ev, dict) and ev.get("ok"):
        result_follow = True
        logger.info(
            "[browser] Follow step OK: %s (resolved row handle=%r)",
            ev.get("detail", ""),
            ev.get("handle") or hint or "?",
        )
        await asyncio.sleep(2.5)
    else:
        detail = (ev or {}).get("detail", "?") if isinstance(ev, dict) else "?"
        logger.info("[browser] Follow walk found no poster control (%r); Playwright fallbacks...", detail)
        art = page.locator("article")
        fallback_locs = [
            (art.get_by_role("button", name=re.compile(r"^(Follow|Follow back)$", re.I)).first, "button-exact"),
            (art.get_by_role("button", name=re.compile(r"^Follow\s+\S", re.I)).first, "button-follow-user-aria"),
            (art.locator('div[role="button"]').filter(has_text=re.compile(r"^(Follow|Follow back)$", re.I)).first, "div-rb-exact"),
            (
                art.locator('div[role="button"]').filter(has_text=re.compile(r"^Follow\s", re.I)).first,
                "div-rb-follow-prefix",
            ),
        ]
        for loc, label in fallback_locs:
            try:
                if await loc.is_visible(timeout=6000):
                    await loc.scroll_into_view_if_needed()
                    await asyncio.sleep(0.35)
                    await loc.click(timeout=8000)
                    result_follow = True
                    logger.info("[browser] Follow clicked via article-scoped %s.", label)
                    await asyncio.sleep(2.5)
                    break
            except Exception:
                continue
        if not result_follow:
            logger.warning(
                "[browser] Follow was not clicked — poster may already be followed, "
                "or the Follow control is outside <article>. Comment will still run."
            )

    return result_follow


async def _reel_page_open_comment_composer(page: Page) -> None:
    """Scroll toward comments and open the comment sheet / composer if it is hidden."""
    try:
        await page.evaluate("window.scrollTo(0, Math.max(0, document.body.scrollHeight - 400))")
        await asyncio.sleep(0.6)
    except Exception:
        pass
    for aria in ("Comment", "Comments", "댓글"):
        try:
            icon = page.locator(f'svg[aria-label="{aria}"]').first
            if await icon.is_visible(timeout=2000):
                await icon.click()
                await asyncio.sleep(2.2)
                return
        except Exception:
            continue
    for txt in ("View all comments", "View comments", "Add a comment"):
        try:
            b = page.get_by_text(txt, exact=False).first
            if await b.is_visible(timeout=1500):
                await b.click()
                await asyncio.sleep(2.0)
                return
        except Exception:
            continue


async def _reel_page_submit_comment_once(page: Page, keyword: str) -> bool:
    """Single attempt to post ``keyword`` in the reel comment composer."""
    locators = [
        page.locator('textarea[aria-label*="Add a comment" i]'),
        page.locator('textarea[aria-label*="comment" i]'),
        page.locator('textarea[placeholder*="comment" i]'),
        page.locator('div[role="textbox"][aria-label*="comment" i]'),
        page.locator('div[contenteditable="true"][aria-label*="comment" i]'),
        page.get_by_role("textbox", name=re.compile(r"comment", re.I)),
        page.locator("article textarea").first,
        page.locator('textarea').first,
    ]

    for comment_ta in locators:
        try:
            cnt = await comment_ta.count()
            if cnt == 0:
                continue
            first = comment_ta.first
            if not await first.is_visible(timeout=2500):
                continue
            await first.scroll_into_view_if_needed()
            await asyncio.sleep(0.35)
            await first.click(timeout=5000)
            await asyncio.sleep(0.5)
            try:
                await first.fill(keyword)
            except Exception:
                mod = "Meta" if sys.platform == "darwin" else "Control"
                await page.keyboard.press(f"{mod}+a")
                await page.keyboard.type(keyword, delay=55)
            await asyncio.sleep(0.6)
            post_btn = page.locator("form").get_by_role("button", name=re.compile(r"^Post$", re.I))
            if await post_btn.is_visible(timeout=2500):
                await post_btn.click()
                logger.info(f"[browser] Comment submitted: {keyword}")
                await asyncio.sleep(3.5)
                return True
            await page.keyboard.press("Enter")
            logger.info(f"[browser] Comment submitted via Enter: {keyword}")
            await asyncio.sleep(3.5)
            return True
        except Exception:
            continue

    focused = await page.evaluate(
        r"""
        () => {
            const q = (sel) => document.querySelector(sel);
            let el = q('textarea[aria-label*="comment" i]')
                || q('div[role="textbox"][aria-label*="comment" i]')
                || q('div[contenteditable="true"]')
                || q('textarea')
                || q('input[placeholder*="comment" i]');
            if (el) {
                el.scrollIntoView({block:'center'});
                el.focus();
                el.click();
                return true;
            }
            return false;
        }
    """
    )
    if focused:
        await asyncio.sleep(1.0)
        await page.keyboard.type(keyword, delay=60)
        await asyncio.sleep(0.6)
        await page.keyboard.press("Enter")
        logger.info(f"[browser] Comment posted via JS fallback: {keyword}")
        await asyncio.sleep(3.5)
        return True
    return False


async def _reel_page_submit_comment(page: Page, keyword: str) -> bool:
    """Post ``keyword`` in the reel comment composer (current page = reel). Retries IG UI churn."""
    logger.info(f"[browser] Commenting {keyword!r}...")
    for attempt in range(1, 4):
        if attempt > 1:
            logger.info(f"[browser] Comment retry {attempt}/3...")
            try:
                await page.keyboard.press("Escape")
                await asyncio.sleep(0.5)
            except Exception:
                pass
        await _reel_page_open_comment_composer(page)
        if await _reel_page_submit_comment_once(page, keyword):
            return True
        await asyncio.sleep(1.8)
    logger.warning("[browser] Could not find comment input after retries")
    return False


async def _reel_page_follow_and_comment(
    page: Page,
    viewer_username: str,
    keyword: str,
    *,
    author_handle_hint: str = "",
) -> tuple[bool, bool]:
    """Follow the reel poster, then submit the comment keyword."""
    follow_ok = await _reel_page_follow_poster(
        page, viewer_username, author_handle_hint=author_handle_hint
    )
    comment_ok = await _reel_page_submit_comment(page, keyword)
    return follow_ok, comment_ok


async def infer_comment_keyword_from_reel_ui(page: Page, caption_text: str) -> str | None:
    """
    When the caption does not spell out the magic word, scan **visible** public comments for a
    dominant single-token reply (what everyone else typed to unlock the DM).
    """
    try:
        icon = page.locator('svg[aria-label="Comment"]').first
        if await icon.is_visible(timeout=2800):
            await icon.click()
            await asyncio.sleep(2.0)
        else:
            for txt in ("View all comments", "View comments", "Comments"):
                try:
                    b = page.get_by_text(txt, exact=False).first
                    if await b.is_visible(timeout=1200):
                        await b.click()
                        await asyncio.sleep(2.0)
                        break
                except Exception:
                    continue
    except Exception:
        pass

    raw: list[str] = []
    try:
        raw = await page.evaluate(
            r"""() => {
                const out = [];
                const roots = [];
                const d = document.querySelector('[role="dialog"]');
                if (d) roots.push(d);
                const art = document.querySelector('article');
                if (art) roots.push(art);
                if (!roots.length) roots.push(document.body);
                for (const r of roots) {
                    r.querySelectorAll('span[dir="auto"], li span, h2, h3').forEach((el) => {
                        const t = (el.innerText || '').trim();
                        if (t && t.length <= 36 && !t.includes('\n')) out.push(t);
                    });
                }
                return out;
            }"""
        )
    except Exception:
        return None

    if not raw:
        return None

    counts: Counter[str] = Counter()
    display: dict[str, str] = {}
    for line in raw:
        s = line.strip()
        if not re.fullmatch(r"[A-Za-z0-9_]{2,18}", s):
            continue
        low = s.lower()
        if low in COMMENT_MINING_SKIP_WORDS:
            continue
        counts[low] += 1
        display.setdefault(low, s)

    if not counts:
        return None

    cap_low = (caption_text or "").lower()
    best_low, best_n = counts.most_common(1)[0]
    if best_n >= 2:
        logger.info(
            "[browser] Inferred comment keyword %r from public comments (%d×).",
            display[best_low],
            best_n,
        )
        return display[best_low]

    if best_n == 1 and cap_low:
        if re.search(r"(?<![a-z0-9_])" + re.escape(best_low) + r"(?![a-z0-9_])", cap_low):
            logger.info(
                "[browser] Inferred comment keyword %r (single occurrence + appears in caption).",
                display[best_low],
            )
            return display[best_low]

    return None


def _is_generic_comment_keyword(
    kw: str | None,
    default_keyword: str,
    ghost_default_keyword: str | None,
) -> bool:
    if not kw or not str(kw).strip():
        return True
    u = str(kw).strip().lower()
    if u == (default_keyword or "").strip().lower():
        return True
    if ghost_default_keyword and u == ghost_default_keyword.strip().lower():
        return True
    if u == "guide" and (default_keyword or "").strip().upper() == "GUIDE":
        return True
    return False


# ── Browser-only reel engagement (for hybrid native pipeline) ───────────────

async def hybrid_native_browser_reel_session(
    reel_url: str,
    username: str,
    password: str,
    creator_hint: str,
    *,
    default_keyword: str,
    always_engage: bool,
    ghost_default_keyword: str | None,
    dwell_after_comment_seconds: float = 6.0,
    reel_settle_seconds: float = 8.0,
    uppercase_fallback_keyword: bool = False,
) -> tuple[RawContent | None, dict[str, Any]]:
    """
    Single Playwright session for hybrid native:

    login → reel (resolve @handle from JSON/og) → **open profile and Follow** → same reel URL
    → caption + comment → optional display-name fetch only if not already read on profile.

    Web Instagram often omits Follow on the reel surface (no ``<article>``); Follow lives on the
    profile page.
    """
    import os as _os

    cookie_dir = _os.path.join(_os.path.dirname(__file__), "..", "..", "data", "cookies")
    _os.makedirs(cookie_dir, exist_ok=True)
    cookie_path = _os.path.join(cookie_dir, f"{username}.json")

    result: dict[str, Any] = {
        "login_ok": False,
        "follow_ok": False,
        "comment_ok": False,
        "creator_display_name": "",
        "creator_handle": "",
        "gated_type": None,
        "pattern_keyword": None,
        "engage_keyword": _sanitize_hybrid_engage_keyword(
            default_keyword, default_keyword, uppercase_fallback=True
        ),
    }

    pw = None
    browser = None
    try:
        pw = await async_playwright().start()
        browser = await pw.chromium.launch(
            headless=False,
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
        )

        ctx_kwargs: dict = dict(
            user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            viewport={"width": 1280, "height": 800},
            locale="en-US",
            timezone_id="America/New_York",
            has_touch=False,
            is_mobile=False,
            java_script_enabled=True,
        )
        if _os.path.exists(cookie_path):
            ctx_kwargs["storage_state"] = cookie_path
            logger.info("[browser/hybrid] Reusing saved session cookies")

        context = await browser.new_context(**ctx_kwargs)
        await context.add_init_script("Object.defineProperty(navigator,'webdriver',{get:()=>undefined})")
        page = await context.new_page()

        await page.goto("https://www.instagram.com/?hl=en", wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(5)

        async def _dismiss_cookies() -> None:
            for txt in ["Allow all cookies", "Allow essential and optional cookies", "Only allow essential cookies"]:
                try:
                    b = page.get_by_role("button", name=txt)
                    if await b.is_visible(timeout=1500):
                        await b.click()
                        await asyncio.sleep(1)
                        return
                except Exception:
                    continue

        await _dismiss_cookies()

        logged_in = (
            await page.locator('svg[aria-label="Home"]').count() > 0
            or await page.locator(f'a[href="/{username}/"]').count() > 0
        )

        if not logged_in:
            logger.info("[browser/hybrid] Not logged in — navigating to login page...")
            await page.goto("https://www.instagram.com/accounts/login/?hl=en", wait_until="domcontentloaded", timeout=30000)
            await asyncio.sleep(4)
            await _dismiss_cookies()
            try:
                await page.wait_for_selector('input[type="text"], input[name="username"]', timeout=15000)
            except Exception:
                logger.error("[browser/hybrid] Login form not found")
                return None, result

            user_field = page.locator('input[type="text"], input[name="username"]').first
            pass_field = page.locator('input[type="password"], input[name="password"]').first
            await user_field.click()
            await asyncio.sleep(0.3)
            await user_field.type(username, delay=80)
            await asyncio.sleep(0.5)
            await pass_field.click()
            await asyncio.sleep(0.3)
            await pass_field.type(password, delay=100)
            await asyncio.sleep(1)
            login_btn = page.locator('div[role="button"][aria-label="Log In"], button:has-text("Log in")').first
            await login_btn.click()
            await asyncio.sleep(8)
            try:
                save_btn = page.get_by_role("button", name="Save info")
                if await save_btn.is_visible(timeout=5000):
                    await save_btn.click()
                    await asyncio.sleep(3)
            except Exception:
                pass

        for _ in range(3):
            try:
                nn = page.get_by_role("button", name="Not Now")
                if await nn.is_visible(timeout=2000):
                    await nn.click()
                    await asyncio.sleep(2)
            except Exception:
                break

        if "/accounts/login" in page.url:
            logger.error("[browser/hybrid] Login failed — still on login page")
            return None, result
        if "challenge" in page.url or "checkpoint" in page.url:
            logger.warning("[browser/hybrid] Security challenge — waiting 20s")
            await asyncio.sleep(20)

        await context.storage_state(path=cookie_path)
        result["login_ok"] = True
        logger.info("[browser/hybrid] Login OK — cookies saved")

        reel_url_en = reel_url + ("&hl=en" if "?" in reel_url else "?hl=en")
        logger.info(
            "[browser/hybrid] Step 1: Open reel URL to resolve poster (JSON/og; web reel often has no <article>)..."
        )
        await page.goto(reel_url_en, wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(max(3.0, float(reel_settle_seconds)))

        ghost_h = _viewer_ig_handle(username)
        caption_snippet = ""
        try:
            caption_snippet = (
                await page.locator('meta[property="og:description"]').get_attribute("content") or ""
            )
        except Exception:
            pass

        creator_clean = (
            (await _extract_reel_author_handle_from_page(page, username, caption_snippet)) or ""
        ).strip().lstrip("@")
        if _viewer_ig_handle(creator_clean) == ghost_h:
            creator_clean = ""
        if not creator_clean:
            creator_clean = ((creator_hint or "").strip().lstrip("@")) or ""
        if _viewer_ig_handle(creator_clean) == ghost_h:
            creator_clean = ""
        if not creator_clean:
            u = _extract_handle_from_url(reel_url)
            if u and _viewer_ig_handle(u) != ghost_h:
                creator_clean = u
        if not creator_clean:
            h0 = _extract_handle_from_caption_author_hint(caption_snippet)
            if h0 and _viewer_ig_handle(h0) != ghost_h:
                creator_clean = h0.strip().lstrip("@")

        logger.info(
            "[browser/hybrid] Step 2: Poster handle=%r — web UI Follow is on **profile**, not reel chrome.",
            creator_clean or "(none)",
        )
        if creator_clean and _viewer_ig_handle(creator_clean) != ghost_h:
            follow_ok, dn_early = await _profile_follow_then_read_display_name(page, creator_clean)
            result["follow_ok"] = follow_ok
            if dn_early:
                result["creator_display_name"] = dn_early
                logger.info("[browser/hybrid] Display name (from profile visit): %r", dn_early)
            logger.info("[browser/hybrid] Step 3: Returning to exact reel for caption + comment: %s", reel_url_en)
            await page.goto(reel_url_en, wait_until="domcontentloaded", timeout=30000)
            await asyncio.sleep(max(2.5, min(8.0, float(reel_settle_seconds) * 0.65)))
        else:
            logger.warning(
                "[browser/hybrid] No poster handle yet — trying in-reel Follow fallback (usually a no-op on web)."
            )
            follow_ok = await _reel_page_follow_poster(
                page,
                username,
                author_handle_hint=creator_clean,
            )
            result["follow_ok"] = follow_ok

        logger.info("[browser/hybrid] Step 4: Extracting full caption for pattern / comment keyword...")
        preflight = await _extract_reel_caption_rawcontent(page, reel_url, viewer_username=username)
        caption_text = (preflight.text if preflight else "") or ""

        if not creator_clean:
            pc = ((preflight.creator if preflight else "") or "").strip().lstrip("@")
            if _viewer_ig_handle(pc) != ghost_h:
                creator_clean = pc
        if not creator_clean:
            creator_clean = (
                (await _extract_reel_author_handle_from_page(page, username, caption_text)) or ""
            ).strip().lstrip("@")
        if _viewer_ig_handle(creator_clean) == ghost_h:
            creator_clean = ""
        if not creator_clean:
            hint2 = _extract_handle_from_caption_author_hint(caption_text)
            if hint2 and _viewer_ig_handle(hint2) != ghost_h:
                creator_clean = hint2.strip().lstrip("@")

        result["creator_handle"] = creator_clean
        if creator_clean:
            logger.info(f"[browser/hybrid] Reel author handle (for DM / profile): @{creator_clean}")
        else:
            logger.warning(
                "[browser/hybrid] Could not resolve reel author handle after caption — "
                "emulator may rely on open_creator_profile_from_reel."
            )

        gated_type, pattern_kw = detect_gated_pattern(caption_text)
        keyword_from_always_engage = False
        if always_engage and not gated_type:
            gated_type = "comment_keyword"
            pattern_kw = (ghost_default_keyword or default_keyword).strip()
            keyword_from_always_engage = True
            logger.info(
                "[browser/hybrid] instagram_ghost.always_engage=true — default keyword %r until caption/peer refine.",
                pattern_kw,
            )

        caption_specified_kw = bool(
            gated_type == "comment_keyword"
            and pattern_kw
            and not keyword_from_always_engage
            and not _is_generic_comment_keyword(pattern_kw, default_keyword, ghost_default_keyword)
        )

        peer_kw = await infer_comment_keyword_from_reel_ui(page, caption_text)
        if peer_kw and not caption_specified_kw:
            if keyword_from_always_engage or _is_generic_comment_keyword(
                pattern_kw, default_keyword, ghost_default_keyword
            ):
                logger.info(
                    "[browser/hybrid] Using peer-inferred keyword %r instead of generic default %r.",
                    peer_kw,
                    pattern_kw or default_keyword,
                )
                pattern_kw = peer_kw
                gated_type = gated_type or "comment_keyword"
        elif peer_kw and gated_type == "dm_request" and not pattern_kw:
            logger.info(
                "[browser/hybrid] DM-style caption with no magic word — using peer-inferred keyword %r.",
                peer_kw,
            )
            pattern_kw = peer_kw
            gated_type = "comment_keyword"

        # Caption-specified magic words must match exactly (including casing); do not run sanitizers
        # that could strip characters the creator requires.
        if caption_specified_kw and (pattern_kw or "").strip():
            engage_kw = (pattern_kw or "").strip()
        else:
            engage_kw = _sanitize_hybrid_engage_keyword(
                pattern_kw or default_keyword,
                default_keyword,
                uppercase_fallback=uppercase_fallback_keyword,
            )
        result["gated_type"] = gated_type
        result["pattern_keyword"] = pattern_kw
        result["engage_keyword"] = engage_kw
        logger.info(
            "[browser/hybrid] Final comment text %r (gated_type=%r, caption_locked=%s).",
            engage_kw,
            gated_type,
            caption_specified_kw,
        )

        # Follow must succeed before commenting: first profile pass can race empty handle;
        # re-try profile follow once we have the final author handle, then in-reel Follow.
        if creator_clean and _viewer_ig_handle(creator_clean) != ghost_h and not result.get("follow_ok"):
            logger.info(
                "[browser/hybrid] Follow not confirmed yet — retrying profile follow for @%s before comment.",
                creator_clean,
            )
            ok2, dn2 = await _profile_follow_then_read_display_name(page, creator_clean)
            result["follow_ok"] = bool(ok2)
            if dn2 and not (result.get("creator_display_name") or "").strip():
                result["creator_display_name"] = dn2
            if not result["follow_ok"]:
                logger.info("[browser/hybrid] Still not following — trying in-reel Follow before comment.")
                await page.goto(reel_url_en, wait_until="domcontentloaded", timeout=30000)
                await asyncio.sleep(max(2.5, min(8.0, float(reel_settle_seconds) * 0.65)))
                result["follow_ok"] = await _reel_page_follow_poster(
                    page, username, author_handle_hint=creator_clean
                )

        comment_ok = await _reel_page_submit_comment(page, engage_kw)
        result["comment_ok"] = comment_ok
        if not comment_ok:
            logger.warning("[browser/hybrid] Comment may not have been posted")

        try:
            if (not (result.get("creator_display_name") or "").strip()) and creator_clean:
                if _viewer_ig_handle(creator_clean) != ghost_h:
                    logger.info(
                        "[browser/hybrid] Fetching display name from @%s's profile (not loaded earlier)...",
                        creator_clean,
                    )
                    creator_display_name = await _fetch_display_name_from_profile(page, creator_clean)
                    result["creator_display_name"] = creator_display_name or ""
                    if creator_display_name:
                        logger.info("[browser/hybrid] Display name: %r", creator_display_name)
                else:
                    logger.info(
                        "[browser/hybrid] Skipping display-name fetch — no safe author handle (not opening ghost profile)."
                    )
            else:
                logger.info("[browser/hybrid] Skipping extra profile trip — display name already captured.")
        except Exception as e:
            logger.debug("[browser/hybrid] Display name fetch skipped: %s", e)

        dwell = max(0.0, float(dwell_after_comment_seconds))
        if dwell > 0:
            logger.info(f"[browser/hybrid] Holding browser open {dwell:.1f}s before closing...")
            await asyncio.sleep(dwell)

        return preflight, result
    except Exception as e:
        logger.error(f"[browser/hybrid] hybrid_native_browser_reel_session failed: {e}")
        return None, result
    finally:
        for obj in [browser]:
            try:
                if obj:
                    await obj.close()
            except Exception:
                pass
        if pw:
            try:
                await pw.stop()
            except Exception:
                pass


async def browser_engage_reel_comment_follow(
    reel_url: str,
    username: str,
    password: str,
    creator: str,
    keyword: str,
) -> dict[str, Any]:
    """
    Log into Instagram in Playwright, follow the creator, post the comment keyword.

    Used when the Android stage should only handle native DM / CTA surfaces.
    Does not poll DMs or open external links.
    """
    import os as _os

    cookie_dir = _os.path.join(_os.path.dirname(__file__), "..", "..", "data", "cookies")
    _os.makedirs(cookie_dir, exist_ok=True)
    cookie_path = _os.path.join(cookie_dir, f"{username}.json")

    result: dict[str, Any] = {
        "login_ok": False,
        "follow_ok": False,
        "comment_ok": False,
        "creator_display_name": "",
    }

    pw = None
    browser = None
    try:
        pw = await async_playwright().start()
        browser = await pw.chromium.launch(
            headless=False,
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
        )

        ctx_kwargs: dict = dict(
            user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            viewport={"width": 1280, "height": 800},
            locale="en-US",
            timezone_id="America/New_York",
            has_touch=False,
            is_mobile=False,
            java_script_enabled=True,
        )
        if _os.path.exists(cookie_path):
            ctx_kwargs["storage_state"] = cookie_path
            logger.info("[browser] Reusing saved session cookies")

        context = await browser.new_context(**ctx_kwargs)
        await context.add_init_script("Object.defineProperty(navigator,'webdriver',{get:()=>undefined})")
        page = await context.new_page()

        await page.goto("https://www.instagram.com/?hl=en", wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(5)

        async def _dismiss_cookies() -> None:
            for txt in ["Allow all cookies", "Allow essential and optional cookies", "Only allow essential cookies"]:
                try:
                    b = page.get_by_role("button", name=txt)
                    if await b.is_visible(timeout=1500):
                        await b.click()
                        await asyncio.sleep(1)
                        return
                except Exception:
                    continue

        await _dismiss_cookies()

        logged_in = (
            await page.locator('svg[aria-label="Home"]').count() > 0
            or await page.locator(f'a[href="/{username}/"]').count() > 0
        )

        if not logged_in:
            logger.info("[browser] Not logged in — navigating to login page...")
            await page.goto("https://www.instagram.com/accounts/login/?hl=en", wait_until="domcontentloaded", timeout=30000)
            await asyncio.sleep(4)
            await _dismiss_cookies()
            try:
                await page.wait_for_selector('input[type="text"], input[name="username"]', timeout=15000)
            except Exception:
                logger.error("[browser] Login form not found")
                return result

            user_field = page.locator('input[type="text"], input[name="username"]').first
            pass_field = page.locator('input[type="password"], input[name="password"]').first
            await user_field.click()
            await asyncio.sleep(0.3)
            await user_field.type(username, delay=80)
            await asyncio.sleep(0.5)
            await pass_field.click()
            await asyncio.sleep(0.3)
            await pass_field.type(password, delay=100)
            await asyncio.sleep(1)
            login_btn = page.locator('div[role="button"][aria-label="Log In"], button:has-text("Log in")').first
            await login_btn.click()
            await asyncio.sleep(8)
            try:
                save_btn = page.get_by_role("button", name="Save info")
                if await save_btn.is_visible(timeout=5000):
                    await save_btn.click()
                    await asyncio.sleep(3)
            except Exception:
                pass

        for _ in range(3):
            try:
                nn = page.get_by_role("button", name="Not Now")
                if await nn.is_visible(timeout=2000):
                    await nn.click()
                    await asyncio.sleep(2)
            except Exception:
                break

        if "/accounts/login" in page.url:
            logger.error("[browser] Login failed — still on login page")
            return result
        if "challenge" in page.url or "checkpoint" in page.url:
            logger.warning("[browser] Security challenge — waiting 20s")
            await asyncio.sleep(20)

        await context.storage_state(path=cookie_path)
        result["login_ok"] = True
        logger.info("[browser] Login OK — cookies saved")

        creator_clean = creator.lstrip("@")
        follow_ok, creator_display_name = await _profile_follow_then_read_display_name(page, creator_clean)
        result["follow_ok"] = follow_ok
        result["creator_display_name"] = creator_display_name or ""
        if creator_display_name:
            logger.info("[browser] Display name: %r", creator_display_name)

        reel_url_en = reel_url + ("&hl=en" if "?" in reel_url else "?hl=en")
        logger.info("[browser] Navigating to reel for comment...")
        await page.goto(reel_url_en, wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(5)

        result["comment_ok"] = await _reel_page_submit_comment(page, keyword)
        comment_ok = result["comment_ok"]
        if not comment_ok:
            logger.warning("[browser] Comment may not have been posted")
        return result
    except Exception as e:
        logger.error(f"[browser] browser_engage_reel_comment_follow failed: {e}")
        return result
    finally:
        for obj in [browser]:
            try:
                if obj:
                    await obj.close()
            except Exception:
                pass
        if pw:
            try:
                await pw.stop()
            except Exception:
                pass


# ── Full engage pipeline (single persistent session) ─────────────────────────

async def _engage_full_pipeline(
    reel_url: str,
    username: str,
    password: str,
    creator: str,
    keyword: str,
    dm_wait_rounds: int = 4,
    dm_wait_interval: int = 30,
) -> RawContent | None:
    """
    One browser session that stays alive through the entire flow:
      login → navigate → follow → comment → poll DMs (with retries)
      → open DM links → study linked content → return everything.
    """
    import os as _os
    cookie_dir = _os.path.join(_os.path.dirname(__file__), '..', '..', 'data', 'cookies')
    _os.makedirs(cookie_dir, exist_ok=True)
    cookie_path = _os.path.join(cookie_dir, f'{username}.json')

    pw = None
    browser = None
    try:
        pw = await async_playwright().start()
        browser = await pw.chromium.launch(
            headless=False,
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
        )

        # Normal desktop viewport — no zoom hacks
        ctx_kwargs: dict = dict(
            user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            viewport={"width": 1280, "height": 800},
            locale="en-US",
            timezone_id="America/New_York",
            has_touch=False,
            is_mobile=False,
            java_script_enabled=True,
        )
        # Reuse saved cookies if available
        if _os.path.exists(cookie_path):
            ctx_kwargs["storage_state"] = cookie_path
            logger.info("[1/7] Reusing saved session cookies")

        context = await browser.new_context(**ctx_kwargs)
        await context.add_init_script("Object.defineProperty(navigator,'webdriver',{get:()=>undefined})")
        page = await context.new_page()

        # ────────────────── 1. LOGIN ──────────────────
        await page.goto("https://www.instagram.com/?hl=en", wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(5)

        # Dismiss cookie banners
        async def _dismiss_cookies():
            for txt in ["Allow all cookies", "Allow essential and optional cookies", "Only allow essential cookies"]:
                try:
                    b = page.get_by_role("button", name=txt)
                    if await b.is_visible(timeout=1500):
                        await b.click(); await asyncio.sleep(1); return
                except Exception:
                    continue
        await _dismiss_cookies()

        # Check if already logged in (cookies worked)
        logged_in = (
            await page.locator('svg[aria-label="Home"]').count() > 0
            or await page.locator(f'a[href="/{username}/"]').count() > 0
        )

        if logged_in:
            logger.info("[1/7] Already logged in (saved session)")
        else:
            logger.info("[1/7] Not logged in — navigating to login page...")
            await page.goto("https://www.instagram.com/accounts/login/?hl=en", wait_until="domcontentloaded", timeout=30000)
            await asyncio.sleep(4)
            await _dismiss_cookies()

            try:
                await page.wait_for_selector('input[type="text"], input[name="username"]', timeout=15000)
            except Exception:
                logger.error("[1/7] Login form not found")
                return None

            logger.info("[1/7] Typing credentials...")
            user_field = page.locator('input[type="text"], input[name="username"]').first
            pass_field = page.locator('input[type="password"], input[name="password"]').first

            await user_field.click()
            await asyncio.sleep(0.3)
            await user_field.type(username, delay=80)
            await asyncio.sleep(0.5)
            await pass_field.click()
            await asyncio.sleep(0.3)
            await pass_field.type(password, delay=100)
            await asyncio.sleep(1)

            login_btn = page.locator('div[role="button"][aria-label="Log In"], button:has-text("Log in")').first
            await login_btn.click()
            logger.info("[1/7] Credentials submitted, waiting...")
            await asyncio.sleep(8)

            # "Save info" popup
            try:
                save_btn = page.get_by_role("button", name="Save info")
                if await save_btn.is_visible(timeout=5000):
                    await save_btn.click()
                    await asyncio.sleep(3)
            except Exception:
                pass

        # Dismiss "Not Now" / notification popups
        for _ in range(3):
            try:
                nn = page.get_by_role("button", name="Not Now")
                if await nn.is_visible(timeout=2000):
                    await nn.click(); await asyncio.sleep(2)
            except Exception:
                break

        # Verify login
        if "/accounts/login" in page.url:
            logger.error("[1/7] Login failed — still on login page")
            return None
        if "challenge" in page.url or "checkpoint" in page.url:
            logger.warning("[1/7] Security challenge — waiting 20 s")
            await asyncio.sleep(20)

        # Save cookies for next time
        await context.storage_state(path=cookie_path)
        logger.info("[1/7] Login OK — cookies saved")

        # ────────────────── 2. GET DISPLAY NAME, THEN NAVIGATE TO REEL ──────────────────
        creator_clean = creator.lstrip("@")

        # ALWAYS visit the profile page first to read the display name.
        # Instagram DM inbox lists threads by display name, NOT @handle.
        # The reel page has many other people's names (comments, suggestions) — unreliable.
        logger.info(f"[2/7] Fetching display name from @{creator_clean}'s profile page...")
        creator_display_name = await _fetch_display_name_from_profile(page, creator_clean)

        if creator_display_name:
            logger.info(f"[2/7] Display name for DM matching: {creator_display_name!r}")
        else:
            logger.warning(f"[2/7] Could not read display name from profile; DM match will use @{creator_clean} only")

        # Now navigate to the reel
        logger.info("[2/7] Navigating to reel...")
        reel_url_en = reel_url + ("&hl=en" if "?" in reel_url else "?hl=en")
        await page.goto(reel_url_en, wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(5)

        # ────────────────── 3. FOLLOW CREATOR ──────────────────
        logger.info("[3/7] Following creator...")
        try:
            fb = page.get_by_role("button", name="Follow").first
            if await fb.is_visible(timeout=3000):
                await fb.click()
                logger.info(f"[3/7] Followed @{creator}")
                await asyncio.sleep(2)
            else:
                logger.info(f"[3/7] Already following @{creator}")
        except Exception:
            pass

        # ────────────────── 4. POST COMMENT ──────────────────
        logger.info(f"[4/7] Commenting '{keyword}'...")
        comment_ok = False

        # The reel page has the comment textarea: textarea[aria-label="Add a comment…"]
        # First, look for it directly
        comment_ta = page.locator('textarea[aria-label*="Add a comment"]')
        if await comment_ta.count() == 0:
            # Not visible yet — click the comment icon to open comments panel
            try:
                comment_icon = page.locator('svg[aria-label="Comment"]').first
                if await comment_icon.is_visible(timeout=3000):
                    await comment_icon.click()
                    await asyncio.sleep(3)
            except Exception:
                pass

        # Now try to find the textarea
        comment_ta = page.locator('textarea[aria-label*="Add a comment"]')
        if await comment_ta.count() > 0 and await comment_ta.first.is_visible(timeout=3000):
            await comment_ta.first.click()
            await asyncio.sleep(1)

            # After click, Instagram may swap to a new textarea — re-locate
            comment_ta = page.locator('textarea[aria-label*="Add a comment"]')
            if await comment_ta.count() > 0:
                await comment_ta.first.fill(keyword)
                logger.info(f"[4/7] Typed '{keyword}' into comment field")
                await asyncio.sleep(1)

                # Click Post button
                post_btn = page.locator('form').get_by_role("button", name="Post")
                if await post_btn.is_visible(timeout=3000):
                    await post_btn.click()
                    comment_ok = True
                    logger.info(f"[4/7] Comment submitted: {keyword}")
                else:
                    # Fallback: submit via keyboard
                    await page.keyboard.press("Enter")
                    comment_ok = True
                    logger.info(f"[4/7] Comment submitted via Enter: {keyword}")
                await asyncio.sleep(4)
        else:
            # Fallback: JS approach for edge cases
            logger.info("[4/7] textarea not found via locator, trying JS...")
            focused = await page.evaluate(r"""
                () => {
                    let el = document.querySelector('textarea[aria-label*="comment" i]')
                         || document.querySelector('textarea')
                         || document.querySelector('input[placeholder*="comment" i]');
                    if (el) { el.scrollIntoView({block:'center'}); el.focus(); el.click(); return true; }
                    return false;
                }
            """)
            if focused:
                await asyncio.sleep(1.5)
                # Re-focus after swap
                await page.evaluate(r"""
                    () => {
                        let el = document.querySelector('textarea') || document.querySelector('input[placeholder*="comment" i]');
                        if (el) { el.focus(); }
                    }
                """)
                await asyncio.sleep(0.5)
                await page.keyboard.type(keyword, delay=70)
                await asyncio.sleep(1)
                await page.keyboard.press("Enter")
                comment_ok = True
                logger.info(f"[4/7] Comment posted via JS fallback: {keyword}")
                await asyncio.sleep(4)
            else:
                logger.warning("[4/7] Could not find comment input")

        if not comment_ok:
            logger.warning("[4/7] Comment may not have been posted")

        # ────────────────── 5. POLL DMs WITH RETRIES ──────────────────
        dm_text = ""
        dm_links: list[str] = []

        for attempt in range(1, dm_wait_rounds + 1):
            wait_secs = dm_wait_interval if attempt == 1 else dm_wait_interval
            logger.info(f"[5/7] Waiting {wait_secs}s for DM (attempt {attempt}/{dm_wait_rounds})...")
            await asyncio.sleep(wait_secs)

            logger.info("[5/7] Checking DMs...")
            try:
                await page.goto(
                    "https://www.instagram.com/direct/inbox/?hl=en",
                    wait_until="networkidle",
                    timeout=60000,
                )
            except Exception:
                await page.goto(
                    "https://www.instagram.com/direct/inbox/?hl=en",
                    wait_until="domcontentloaded",
                    timeout=30000,
                )
            await asyncio.sleep(5)
            await _dismiss_popups(page)
            await _dm_click_primary_tab_if_present(page)
            await asyncio.sleep(1.5)

            thread_opened = False
            pick = await _dm_open_top_thread(page, creator_display_name, creator_clean)
            if pick:
                logger.info(f"[5/7] Opened DM thread via: {pick[:120]}")
                await asyncio.sleep(2)
                thread_opened = await _dm_wait_thread_opened(page, timeout_ms=22000)

            if not thread_opened:
                # Retry once: inbox sometimes paints after a short delay
                await asyncio.sleep(2)
                pick2 = await _dm_open_top_thread(page, creator_display_name, creator_clean)
                if pick2:
                    logger.info(f"[5/7] Retry open thread: {pick2[:120]}")
                    await asyncio.sleep(2)
                    thread_opened = await _dm_wait_thread_opened(page, timeout_ms=15000)

            if not thread_opened:
                logger.info(f"[5/7] No DM thread opened yet (attempt {attempt})")
                continue

            thread_url_here = page.url
            if "/direct/t/" not in thread_url_here:
                logger.warning(f"[5/7] Expected /direct/t/ thread URL, got {thread_url_here!r}")
                continue

            # ── Try desktop extraction first (thread is already open) ──
            logger.info("[5/7] Reading DM content from desktop thread...")
            await asyncio.sleep(2)
            await _dm_mobile_scroll_thread_to_end(page)
            await _dm_mobile_tap_expand_truncated(page)
            dm_text, dm_links = await _dm_extract_thread_text_and_links(page)
            structural = await _dm_collect_structural_links(page)
            dm_links = list(dict.fromkeys([*dm_links, *structural]))

            if dm_text or dm_links:
                logger.info(
                    f"[5/7] Desktop DM extraction: {len(dm_text)} chars, {len(dm_links)} link(s)"
                )

            # ── If desktop got nothing useful, fall back to mobile context ──
            if not dm_text and not dm_links:
                logger.info(
                    "[5/7] Desktop extraction empty — falling back to mobile web "
                    "(some CTA buttons only render on mobile)..."
                )
                dm_text, dm_links = await _dm_mobile_thread_snapshot(
                    browser, pw, context, thread_url_here
                )

            if dm_text or dm_links:
                logger.info(f"[5/7] DM found! text={len(dm_text)} chars, links={len(dm_links)}")
                break
            logger.info(f"[5/7] Thread open but no useful content yet (attempt {attempt})")

        if not dm_text and not dm_links:
            logger.warning("[5/7] No DM received after all attempts")

        # ────────────────── 6. CLICK & STUDY EVERY DM LINK ──────────────────
        guide_texts: list[str] = []
        guide_all_links: list[str] = []

        useful_dm_links = [
            l
            for l in dm_links
            if _is_useful_link(l) or ("l.instagram.com" in l.lower())
        ]

        # Resolve any remaining redirect wrappers before opening
        if useful_dm_links:
            logger.info(f"[6/7] Found {len(useful_dm_links)} link(s) in DMs, resolving redirects...")
            useful_dm_links = await _resolve_redirects(useful_dm_links)
            # Re-filter after resolution (some resolve to instagram.com itself)
            useful_dm_links = [l for l in useful_dm_links if _is_useful_link(l)]
            logger.info(f"[6/7] After redirect resolution: {len(useful_dm_links)} useful link(s), studying each...")

        for i, link in enumerate(useful_dm_links[:3], 1):
            logger.info(f"[6/7] Opening DM link {i}: {link}")
            try:
                # ── YouTube: use transcript + metadata pipeline (no browser) ──
                if is_youtube_url(link):
                    logger.info(f"[6/7] YouTube detected — using transcript pipeline")
                    from nemoclaw.agents.youtube import extract_youtube
                    yt_raw = await extract_youtube(link)
                    if yt_raw and yt_raw.text:
                        guide_texts.append(
                            f"--- YOUTUBE VIDEO: {yt_raw.title or link} ---\n{yt_raw.text}"
                        )
                        if yt_raw.creator:
                            guide_all_links.append(link)
                        logger.info(
                            f"[6/7] YouTube extracted: '{yt_raw.title}' "
                            f"({len(yt_raw.text)} chars, "
                            f"transcript={'yes' if getattr(yt_raw, 'has_transcript', False) else 'no'})"
                        )
                    else:
                        logger.warning(f"[6/7] YouTube extraction returned no content for {link}")
                    continue

                # ── All other links: browser scrape ──────────────────────────
                link_page = await context.new_page()
                await link_page.goto(link, wait_until="domcontentloaded", timeout=30000)
                await asyncio.sleep(3)

                final_url = link_page.url

                # Check if a redirect landed us on YouTube
                if is_youtube_url(final_url):
                    logger.info(f"[6/7] Redirect landed on YouTube — switching to transcript pipeline")
                    await link_page.close()
                    from nemoclaw.agents.youtube import extract_youtube
                    yt_raw = await extract_youtube(final_url)
                    if yt_raw and yt_raw.text:
                        guide_texts.append(
                            f"--- YOUTUBE VIDEO: {yt_raw.title or final_url} ---\n{yt_raw.text}"
                        )
                        guide_all_links.append(final_url)
                        logger.info(
                            f"[6/7] YouTube extracted: '{yt_raw.title}' ({len(yt_raw.text)} chars)"
                        )
                    else:
                        logger.warning(f"[6/7] YouTube extraction returned no content for {final_url}")
                    continue

                logger.info(f"[6/7] Landed on: {final_url}")

                # GitHub repos: scrape README content
                if is_github_url(final_url):
                    logger.info(f"[6/7] GitHub detected — scraping repository page")

                body, sub_links = await _scrape_page_content(link_page)
                title = await link_page.title() or ""

                if body:
                    guide_texts.append(f"--- LINKED CONTENT: {title or final_url} ---\n{body}")
                guide_all_links.extend([l for l in sub_links if _is_useful_link(l)])

                # if the page itself has a prominent link (e.g. Linktree → Notion)
                deeper = _find_guide_link([l for l in sub_links if _is_useful_link(l)])
                if deeper and deeper != link:
                    logger.info(f"[6/7] Following deeper link: {deeper}")
                    try:
                        # Check if the deeper link is YouTube before opening in browser
                        if is_youtube_url(deeper):
                            from nemoclaw.agents.youtube import extract_youtube
                            yt_raw = await extract_youtube(deeper)
                            if yt_raw and yt_raw.text:
                                guide_texts.append(
                                    f"--- YOUTUBE VIDEO: {yt_raw.title or deeper} ---\n{yt_raw.text}"
                                )
                                guide_all_links.append(deeper)
                        else:
                            await link_page.goto(deeper, wait_until="domcontentloaded", timeout=30000)
                            await asyncio.sleep(3)
                            deep_body, deep_links = await _scrape_page_content(link_page)
                            deep_title = await link_page.title() or ""
                            if deep_body and len(deep_body) > 50:
                                guide_texts.append(f"--- DEEP CONTENT: {deep_title or deeper} ---\n{deep_body}")
                                guide_all_links.extend([l for l in deep_links if _is_useful_link(l)])
                    except Exception:
                        pass

                await link_page.close()
            except Exception as e:
                logger.warning(f"[6/7] Failed to study link {link}: {e}")

        # ────────────────── 7. ASSEMBLE RESULT ──────────────────
        all_text_parts = []
        if dm_text:
            all_text_parts.append(f"--- DM MESSAGES ---\n{dm_text}")
        all_text_parts.extend(guide_texts)

        all_collected_links = list(set(dm_links + guide_all_links))

        if all_text_parts:
            logger.info(f"[7/7] Assembled {len(all_text_parts)} content sections, {len(all_collected_links)} links")
            return RawContent(
                source_url=reel_url,
                source_type="instagram_dm",
                title="DM + Linked Content",
                text="\n\n".join(all_text_parts),
                links=all_collected_links,
                creator=creator,
            )

        logger.warning("[7/7] No content collected from engage pipeline")
        return None

    except Exception as e:
        logger.error(f"Engage pipeline error: {e}")
        return None
    finally:
        for obj in [browser]:
            try:
                if obj: await obj.close()
            except Exception:
                pass
        if pw:
            try: await pw.stop()
            except Exception: pass


# ── Bio-link extraction (public, no login) ───────────────────────────────────

async def _direct_extract_bio_link(handle: str) -> RawContent | None:
    pw = None
    browser = None
    try:
        handle = handle.lstrip("@")
        pw = await async_playwright().start()
        browser = await pw.chromium.launch(headless=False)
        ctx = await browser.new_context(viewport={"width": 1280, "height": 900})
        page = await ctx.new_page()

        await page.goto(f"https://www.instagram.com/{handle}/", wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(3)
        await _dismiss_popups(page)

        # find bio link
        bio_url = ""
        try:
            bl = page.locator('a[href*="l.instagram.com"]').first
            if await bl.is_visible(timeout=3000):
                bio_url = await bl.get_attribute("href") or ""
                await bl.click(); await asyncio.sleep(4)
        except Exception:
            pass
        if not bio_url:
            try:
                ext = await page.evaluate(r"""
                    () => {
                        for (const a of document.querySelectorAll('a[href]')) {
                            const h = a.href;
                            if (h && h.startsWith('http') && !h.includes('instagram.com') && !h.includes('facebook.com'))
                                return h;
                        }
                        return '';
                    }
                """)
                if ext:
                    bio_url = ext
                    await page.goto(bio_url, wait_until="domcontentloaded", timeout=15000)
                    await asyncio.sleep(3)
            except Exception:
                pass
        if not bio_url:
            return None

        body, links = await _scrape_page_content(page)
        return RawContent(
            source_url=bio_url,
                source_type="bio_link",
                title="Bio Link Resources",
            text=body,
            links=links,
                creator=handle,
        )
    except Exception as e:
        logger.error(f"Bio link extraction error: {e}")
        return None
    finally:
        try:
            if browser: await browser.close()
        except Exception: pass
        try:
            if pw: await pw.stop()
        except Exception: pass


# ── ReelsAgent ───────────────────────────────────────────────────────────────

class ReelsAgent:
    """
    Orchestrates the full Instagram Reels knowledge-extraction pipeline.

    Modes:
      safe   — extract caption + visible text only (no login)
      engage — login with ghost account, follow, comment, poll DMs,
               click links, study content, return everything
    """

    def __init__(self, llm: Any, browser: Any, config: dict):
        self.llm = llm
        self.browser = browser
        self.config = config
        self._ghost = config.get('instagram_ghost', {})
        self._mode = config.get('agent', {}).get('mode', 'safe')

    @property
    def can_engage(self) -> bool:
        return (
            self._mode == 'engage'
            and bool(self._ghost.get('username'))
            and bool(self._ghost.get('password'))
        )

    async def extract(self, url: str) -> RawContent | None:
        # ── 1. Caption (always, no login needed) ──
        logger.info("Extracting caption via direct Playwright...")
        caption_raw = await _direct_extract_caption(url)

        if not caption_raw:
            logger.warning("Direct extraction failed, trying LLM fallback...")
            caption_raw = await self._llm_extract_caption(url)
        if not caption_raw:
            logger.error("All caption extraction methods failed")
            return None

        caption_text = caption_raw.text
        gated_type, keyword = detect_gated_pattern(caption_text)
        creator = caption_raw.creator or _extract_handle_from_url(url)

        if gated_type:
            logger.info(f"Detected gated content: type={gated_type}, keyword={keyword}")

        default_kw = (self._ghost.get("default_keyword") or "GUIDE").strip()
        force_engage = bool(self._ghost.get("always_engage"))
        effective_type = gated_type
        effective_kw = keyword
        if self.can_engage and force_engage and not effective_type:
            effective_type = "comment_keyword"
            effective_kw = default_kw
            logger.info(
                f"instagram_ghost.always_engage=true — running engage pipeline "
                f"(default_keyword={effective_kw!r})"
            )

        if self.can_engage and not effective_type:
            logger.info(
                "Engage mode is on, but the caption did not match any gated CTA pattern "
                "(comment keyword, type/drop, link in bio, DM/follow prompts). "
                "Skipping login, follow, comment, and DM — only the caption will be analyzed. "
                "To always run engage, set instagram_ghost.always_engage: true "
                "and optional instagram_ghost.default_keyword in config.yaml."
            )
        elif effective_type and not self.can_engage:
            logger.warning(
                "Caption looks gated but engage is off (mode=safe or missing instagram_ghost credentials)."
            )

        parts = [caption_text]
        all_links: list[str] = list(caption_raw.links)
        reported_engage_kw = keyword

        # ── 2. Engage pipeline (single session: login→comment→DM→study links) ──
        if effective_type and self.can_engage:
            if effective_kw is not None:
                engage_keyword = effective_kw
            elif effective_type == "dm_request":
                engage_keyword = "Hi! I'd love to get the free guide. Thank you!"
            else:
                engage_keyword = default_kw
            reported_engage_kw = engage_keyword
            logger.info(f"Starting full engage pipeline (keyword='{engage_keyword}')...")

            dm_result = await _engage_full_pipeline(
                reel_url=url,
                username=self._ghost['username'],
                password=self._ghost['password'],
                creator=creator,
                keyword=engage_keyword,
                dm_wait_rounds=4,
                dm_wait_interval=30,
            )

            if dm_result and dm_result.text:
                parts.append(dm_result.text)
                all_links.extend(dm_result.links)
                logger.info(f"Engage pipeline returned {len(dm_result.text)} chars")
            else:
                logger.warning("Engage pipeline returned no content")

        # ── 3. Bio link (if that's the gated pattern) ──
        if effective_type == "bio_link" and creator:
            logger.info(f"Extracting bio link for @{creator}...")
            bio = await _direct_extract_bio_link(creator)
            if bio:
                parts.append(f"\n--- BIO LINK ---\n{bio.text}")
                all_links.extend(bio.links)

        # ── 4. If no engage result, try guide links from the caption page ──
        if len(parts) == 1:
            guide = _find_guide_link(all_links)
            if guide:
                logger.info(f"No engage content — trying guide link: {guide}")
                pw2 = None; br2 = None
                try:
                    pw2 = await async_playwright().start()
                    br2 = await pw2.chromium.launch(headless=False)
                    ctx2 = await br2.new_context(viewport={"width": 1280, "height": 900})
                    pg2 = await ctx2.new_page()
                    await pg2.goto(guide, wait_until="domcontentloaded", timeout=30000)
                    body, links = await _scrape_page_content(pg2)
                    title = await pg2.title() or ""
                    if body and len(body) > 50:
                        parts.append(f"\n--- GUIDE: {title} ---\n{body}")
                        all_links.extend([l for l in links if _is_useful_link(l)])
                except Exception as e:
                    logger.warning(f"Guide link extraction failed: {e}")
                finally:
                    try:
                        if br2:
                            await br2.close()
                    except Exception:
                        pass
                    try:
                        if pw2:
                            await pw2.stop()
                    except Exception:
                        pass

        combined = "\n\n".join(parts)
        return RawContent(
            source_url=url,
            source_type="instagram_reel",
            title=caption_raw.title,
            text=combined,
            links=list(set(all_links)),
            creator=creator,
            gated_type=gated_type,
            engage_keyword=reported_engage_kw,
        )

    # ── LLM fallback (only if direct Playwright fails completely) ──

    async def _llm_extract_caption(self, url: str) -> RawContent | None:
        result_holder: list[RawContent] = []
        tools = Tools()

        @tools.action(description="Save the reel caption and any visible links or text.")
        async def save_reel_content(
            title: str = "", content: str = "", links: str = "", creator_handle: str = "",
        ) -> ActionResult:
            link_list = [l.strip() for l in links.split(",") if l.strip()] if links else []
            result_holder.append(RawContent(
                source_url=url, source_type="instagram_reel",
                title=title or None, text=content,
                links=link_list, creator=creator_handle.lstrip("@"),
            ))
            return ActionResult(extracted_content="Reel caption saved.")

        task = REELS_EXTRACT_TASK.format(url=url)
        agent = Agent(
            task=task, llm=self.llm, browser=self.browser, tools=tools,
            extend_system_message=EXTRACTION_SYSTEM_PROMPT,
            use_vision=False, llm_timeout=180,
            max_clickable_elements_length=15000, max_actions_per_step=3,
        )
        try:
            history = await agent.run(max_steps=15)
            if not result_holder and history.final_result():
                result_holder.append(RawContent(
                    source_url=url, source_type="instagram_reel",
                    title=None, text=history.final_result(),
                    links=[], creator=_extract_handle_from_url(url),
                ))
        except Exception as e:
            logger.error(f"LLM caption extraction error: {e}")
        return result_holder[0] if result_holder else None
