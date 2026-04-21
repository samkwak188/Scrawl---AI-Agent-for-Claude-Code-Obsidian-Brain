"""
NemoClaw YouTube Agent

Extracts transcripts and metadata from YouTube videos using:
  1. youtube-transcript-api  — free, no API key, gets manual + auto transcripts
  2. yt-dlp                  — free, gets metadata, chapters, description

Both libraries are tried in sequence; either can succeed independently.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any

from nemoclaw.models import RawContent


# ── URL helpers ───────────────────────────────────────────────────────────────

_YT_PATTERNS = [
    r'(?:youtube\.com/watch\?(?:.*&)?v=|youtu\.be/|youtube\.com/embed/|youtube\.com/shorts/)([a-zA-Z0-9_-]{11})',
    r'youtube\.com/.*[?&]v=([a-zA-Z0-9_-]{11})',
]


def extract_video_id(url: str) -> str | None:
    """Extract YouTube video ID from any standard YouTube URL format."""
    for pattern in _YT_PATTERNS:
        m = re.search(pattern, url)
        if m:
            return m.group(1)
    return None


# ── Transcript extraction ─────────────────────────────────────────────────────

def _fetch_transcript_api(video_id: str) -> str:
    """
    Attempt transcript extraction via youtube-transcript-api.
    Prefers manual English transcript; falls back to auto-generated.
    Returns empty string on failure.
    """
    try:
        from youtube_transcript_api import YouTubeTranscriptApi, NoTranscriptFound, TranscriptsDisabled

        # New API (v1.x): YouTubeTranscriptApi().fetch(video_id)
        # Old API (v0.x): YouTubeTranscriptApi.get_transcript(video_id)
        # Try new API first; fall back to old.
        try:
            api = YouTubeTranscriptApi()
            transcript_list = api.list(video_id)
            transcript = None

            # Prefer manually created English transcript
            for lang in ['en', 'en-US', 'en-GB']:
                try:
                    transcript = transcript_list.find_manually_created_transcript([lang])
                    break
                except Exception:
                    continue

            # Fall back to auto-generated
            if transcript is None:
                for lang in ['en', 'en-US', 'en-GB']:
                    try:
                        transcript = transcript_list.find_generated_transcript([lang])
                        break
                    except Exception:
                        continue

            # Last resort: take the first available transcript
            if transcript is None:
                for t in transcript_list:
                    transcript = t
                    break

            if transcript:
                fetched = transcript.fetch()
                # Handle both FetchedTranscript (iterable of snippets) and list of dicts
                segments = []
                for item in fetched:
                    if hasattr(item, 'text'):
                        segments.append(item.text)
                    elif isinstance(item, dict):
                        segments.append(item.get('text', ''))
                return ' '.join(segments)

        except TypeError:
            # Old API style
            data = YouTubeTranscriptApi.get_transcript(video_id)
            return ' '.join(item.get('text', '') for item in data)

    except Exception:
        pass

    return ''


# ── Metadata extraction ───────────────────────────────────────────────────────

def _fetch_metadata_ytdlp(url: str) -> dict:
    """
    Extract video metadata via yt-dlp (title, description, channel, chapters).
    Returns empty dict on failure.
    """
    try:
        import yt_dlp

        ydl_opts = {
            'quiet': True,
            'no_warnings': True,
            'skip_download': True,
            'extract_flat': False,
        }

        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)
            if not info:
                return {}

            chapters = []
            for ch in (info.get('chapters') or []):
                start = int(ch.get('start_time', 0))
                mm, ss = divmod(start, 60)
                hh, mm = divmod(mm, 60)
                ts = f"{hh}:{mm:02d}:{ss:02d}" if hh else f"{mm}:{ss:02d}"
                chapters.append(f"[{ts}] {ch.get('title', '')}")

            return {
                'title': info.get('title', ''),
                'description': (info.get('description') or '')[:3000],
                'channel': info.get('uploader') or info.get('channel', ''),
                'view_count': info.get('view_count'),
                'like_count': info.get('like_count'),
                'upload_date': info.get('upload_date', ''),
                'duration_string': info.get('duration_string', ''),
                'chapters': chapters,
                'tags': info.get('tags') or [],
            }

    except Exception:
        pass

    return {}


# ── Main async entry point ────────────────────────────────────────────────────

async def extract_youtube(url: str) -> RawContent | None:
    """
    Extract transcript + metadata from a YouTube video.

    Runs CPU-bound library calls in a thread executor so they don't
    block the async event loop.

    Returns a RawContent with source_type='youtube_video', or None if
    the URL isn't a YouTube video or extraction completely fails.
    """
    video_id = extract_video_id(url)
    if not video_id:
        return None

    loop = asyncio.get_event_loop()

    # Run both extraction calls concurrently in threads
    transcript_task = loop.run_in_executor(None, _fetch_transcript_api, video_id)
    metadata_task = loop.run_in_executor(None, _fetch_metadata_ytdlp, url)

    transcript_text, meta = await asyncio.gather(transcript_task, metadata_task)

    title = meta.get('title', '') or f'YouTube Video {video_id}'
    channel = meta.get('channel', '')
    description = meta.get('description', '')
    chapters = meta.get('chapters', [])
    duration = meta.get('duration_string', '')
    upload_date = meta.get('upload_date', '')

    # Bail out only if we have absolutely nothing
    if not transcript_text and not title and not description:
        return None

    # ── Build rich combined text for the analysis engine ─────────────────────
    parts: list[str] = []

    parts.append(f"VIDEO TITLE: {title}")

    if channel:
        parts.append(f"CHANNEL: {channel}")
    if duration:
        parts.append(f"DURATION: {duration}")
    if upload_date:
        # Format YYYYMMDD → YYYY-MM-DD
        try:
            d = upload_date
            parts.append(f"UPLOADED: {d[:4]}-{d[4:6]}-{d[6:]}")
        except Exception:
            parts.append(f"UPLOADED: {upload_date}")

    if description:
        parts.append(f"\nDESCRIPTION:\n{description}")

    if chapters:
        parts.append("\nCHAPTERS / TIMESTAMPS:")
        parts.extend(chapters)

    if transcript_text:
        # Truncate very long transcripts — keep first 12 000 chars which covers ~90 min video
        truncated = transcript_text[:12000]
        if len(transcript_text) > 12000:
            truncated += "\n[... transcript truncated ...]"
        parts.append(f"\nFULL TRANSCRIPT:\n{truncated}")
    else:
        parts.append("\n[No transcript available — analysis based on title, description, and chapters only]")

    combined_text = "\n".join(parts)

    return RawContent(
        source_url=url,
        source_type="youtube_video",
        title=title,
        text=combined_text,
        links=[],
        creator=channel,
        video_id=video_id,
        has_transcript=bool(transcript_text),
    )
