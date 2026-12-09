#!/usr/bin/env python3
# CodeRule: Retain all existing functions, constants, TTS rules, deduplication/filtering logic,
# 5-voice roster, 165s cap, and FFmpeg assembly intact; keep SLOT_NEWS slightly lower inside the
# upper box with safe right margin and keep SLOT_PHOTO aligned to the lower frame.
"""
Brahmins TV - Top 25 News Shots Vertical (9:16) Bulletin Builder
Uses edge-tts neural voices with 5 distinct speaker profiles, retry & fallback
resilience, a dedicated opening beat + 1.1s pause before story #1, a guaranteed
closing segment within the 165s cap, targeted Tamil/English pronunciation
rules, non-news filtering, near-duplicate removal, and 720x1280 MP4 output.
"""

import asyncio
import csv
import datetime as dt
import hashlib
import io
import json
import math
import os
import re
import subprocess
import tempfile
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Set, Tuple

import edge_tts
from PIL import Image, ImageDraw, ImageFont

# 720p vertical (9:16): 720x1280
W, H = 720, 1280
FPS = 24
TARGET_MAX_ITEMS = 25          # Non-rigid target: airs fewer if fewer fresh stories exist
TARGET_MAX_SECONDS = 165.0     # Strict 2m 45s cap for Shorts / Reels
DEDUP_LOOKBACK_HOURS = 36
MAX_STORY_AGE_HOURS = float(os.environ.get("MAX_STORY_AGE_HOURS", "5"))
FALLBACK_AGE_STEPS_HOURS: Tuple[float, ...] = (24.0, 72.0)
SEGMENT_TAIL_PAD_SEC = 0.55    # Clean pause after narration so audio never bleeds across cuts
OPENING_PAUSE_SEC = 1.10       # Clear pause after opening line before Story 01 begins
CLOSING_SPOKEN_TEXT = (
    "That is all in this bulletin on Brahmins TV. "
    "Stay tuned for more updates."
)
CLOSING_HEADLINE_TEXT = "Brahmins TV — Unbowed. Unafraid."
BULLETIN_CARDS_JSON_PATH = os.environ.get("BULLETIN_CARDS_JSON_PATH", "top25_current_bulletin.json")

TEMPLATE_PATH = os.environ.get("STUDIO_TEMPLATE_PATH", "assets/studio_template_9x16.png")

# Full-screen mobile safe layout:
# SLOT_NEWS sits slightly lower inside the upper purple box below the red BREAKING NEWS banner
# SLOT_PHOTO fills the lower gold-bordered visual frame cleanly
SLOT_NEWS: Tuple[int, int, int, int] = (28, 376, 620, 616)
SLOT_PHOTO: Tuple[int, int, int, int] = (26, 650, 694, 1086)

LOCAL_SOURCE_CANDIDATES = [
    "top50.json",
    "top50.csv",
    "archive.json",
    "archive.csv",
    "data/top50.json",
    "data/top50.csv",
    "data/archive.json",
    "data/archive.csv",
]

# 5 distinct voice profiles (3 Female + 2 Male) with distinct neural voices, pitch, and rate
FIVE_VOICE_ROSTER: List[Dict[str, Any]] = [
    {"id": "F1", "gender": "F", "voice": "en-IN-NeerjaNeural", "rate": "+1%", "pitch": "+0Hz"},
    {"id": "M1", "gender": "M", "voice": "en-IN-PrabhatNeural", "rate": "+0%", "pitch": "+0Hz"},
    {"id": "F2", "gender": "F", "voice": "en-GB-SoniaNeural", "rate": "+2%", "pitch": "+1Hz"},
    {"id": "M2", "gender": "M", "voice": "en-GB-RyanNeural", "rate": "-1%", "pitch": "-2Hz"},
    {"id": "F3", "gender": "F", "voice": "en-AU-NatashaNeural", "rate": "+1%", "pitch": "+0Hz"},
]

VIRAL_KEYWORDS = [
    "breaking", "shocking", "viral", "alert", "massive", "huge", "major",
    "row", "clash", "probe", "arrest", "scam", "crisis", "warning", "surge",
    "ban", "verdict", "resigns", "sacked", "live", "urgent", "blast", "flood",
]

# Non-news evergreen, bio/profile stub, and generic launch-roundup patterns
NON_NEWS_TITLE_PATTERNS = [
    r"^profile\s+overview\s*:",
    r"^biography\s*:",
    r"^the\s+evolution\s+of\b",
    r"^a\s+brief\s+history\s+of\b",
    r"^how\s+to\b",
    r"^why\s+.*\s+matters\b",
    r"^understanding\s+the\b",
    r"^explainer:\s*",
    r"\bculture\s+among\s+indian\s+youths?\b",
    r"^upcoming\s+.*\b(?:launches?|models?|phones?|smartphones?)\b",
]

NEWS_ACTION_GUARD_WORDS = {
    "arrest", "arrested", "probe", "ban", "banned", "court", "verdict", "order",
    "bill", "parliament", "minister", "police", "crash", "fire", "killed", "dead",
    "injured", "launch", "launched", "announces", "announced", "strike", "protest",
    "summons", "raid", "seized", "rbi", "sebi", "cabinet", "election", "alert",
}

EXPLICIT_WORD_EXPANSIONS: Dict[str, str] = {
    "HC": "High Court",
    "SC": "Supreme Court",
    "M/s": "Messers",
}

# Specific Tamil/English phonetic overrides for crisp TTS pronunciation
SPECIFIC_TTS_WORDS: Dict[str, str] = {
    "Madurai": "Maduray",
    "madurai": "Maduray",
    "Karthigai": "Kaarthigai",
    "karthigai": "Kaarthigai",
    "Kazhagam": "Kalagam",
    "kazhagam": "kalagam",
}

PRONOUNCEABLE_ACRONYMS: Set[str] = {
    "ISRO", "NASA", "NATO", "AIIMS", "COVID", "NEET", "UPSC", "SEBI", "TRAI",
    "UIDAI", "NITI", "AYUSH", "FEMA", "PMLA", "UAPA", "POCSO", "MGNREGA",
    "BRICS", "QUAD", "ASEAN", "OPEC", "FIFA", "UEFA", "BCCI", "IPL", "WPL",
    "ICMR", "DRDO", "HAL", "BHEL", "ONGC", "NTPC", "GAIL", "IRCTC", "NDMA",
    "IMD", "NDRF", "SDRF", "CRPF", "BSF", "CISF", "NSG", "IAF", "INS",
}

STOP_TOKENS: Set[str] = {
    "the", "a", "an", "in", "on", "at", "to", "for", "of", "and", "or",
    "with", "by", "from", "as", "is", "are", "was", "were", "over", "after",
    "amid", "ahead", "into", "new", "india", "indian",
}

FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
]


def load_font(size: int) -> ImageFont.FreeTypeFont:
    for path in FONT_CANDIDATES:
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def clean_display_text(text: Any) -> str:
    s = str(text or "")
    s = re.sub(r"<[^>]+>", " ", s)
    s = (
        s.replace("&amp;", "&")
        .replace("&quot;", '"')
        .replace("&#39;", "'")
        .replace("&apos;", "'")
        .replace("&nbsp;", " ")
    )
    return re.sub(r"\s+", " ", s).strip()


def _replace_zh_with_l(text: str) -> str:
    def _sub(match: re.Match) -> str:
        tok = match.group(0)
        if tok.isupper() or tok[0].isupper():
            return "L"
        return "l"

    return re.sub(r"zh", _sub, text, flags=re.IGNORECASE)


def expand_for_tts(text: str) -> str:
    s = clean_display_text(text)
    s = re.sub(r"\bBrahmans?\b", "Braahmins", s, flags=re.IGNORECASE)
    s = re.sub(r"\bBrahmins\b", "Braahmins", s, flags=re.IGNORECASE)

    for abbr, full_form in EXPLICIT_WORD_EXPANSIONS.items():
        s = re.sub(r"\b" + re.escape(abbr) + r"\b", full_form, s)

    for word, spoken in SPECIFIC_TTS_WORDS.items():
        s = re.sub(r"\b" + re.escape(word) + r"\b", spoken, s)

    s = _replace_zh_with_l(s)

    def _format_plural_acronym(match: re.Match) -> str:
        base = match.group(1)
        if base in PRONOUNCEABLE_ACRONYMS:
            return base + "s"
        return " ".join(list(base)) + "s"

    s = re.sub(r"\b([A-Z]{2,6})s\b", _format_plural_acronym, s)

    def _format_acronym(match: re.Match) -> str:
        token = match.group(0)
        if token in ("I", "A"):
            return token
        if token in PRONOUNCEABLE_ACRONYMS:
            return token
        return " ".join(list(token))

    s = re.sub(r"\b[A-Z]{2,6}\b", _format_acronym, s)
    return re.sub(r"\s+", " ", s).strip()


def _is_non_news_item(title: str) -> bool:
    low = clean_display_text(title).lower()
    if re.match(r"^profile\s+overview\s*:", low) or re.match(r"^upcoming\s+.*\b(?:launches?|models?|phones?|smartphones?)\b", low):
        return True
    words = set(re.findall(r"[a-z]+", low))
    if words & NEWS_ACTION_GUARD_WORDS:
        return False
    for pat in NON_NEWS_TITLE_PATTERNS:
        if re.search(pat, low):
            return True
    return False


def _topic_tokens(title: str) -> Set[str]:
    norm = re.sub(r"[^a-z0-9]+", " ", clean_display_text(title).lower())
    toks = set()
    for t in norm.split():
        if len(t) < 3 or t in STOP_TOKENS:
            continue
        stem = t[:6] if len(t) > 6 else t
        toks.add(stem)
    return toks


def _is_near_duplicate(title: str, seen_token_sets: List[Set[str]]) -> bool:
    cur = _topic_tokens(title)
    if len(cur) < 3:
        return False
    for prev in seen_token_sets:
        if not prev:
            continue
        overlap = len(cur & prev)
        union = len(cur | prev)
        jaccard = overlap / max(1, union)
        min_cov = overlap / max(1, min(len(cur), len(prev)))
        if jaccard >= 0.45 or (overlap >= 4 and min_cov >= 0.55):
            return True
    return False


def _get_ist_now() -> dt.datetime:
    ist = dt.timezone(dt.timedelta(hours=5, minutes=30))
    return dt.datetime.now(ist)


def _format_ist_timestamp() -> str:
    return _get_ist_now().strftime("%d %b %Y, %I:%M %p IST")


def _story_fingerprint(title: str) -> str:
    norm = re.sub(r"[^a-z0-9]+", " ", clean_display_text(title).lower()).strip()
    return hashlib.sha1(norm.encode("utf-8")).hexdigest()[:16]


def load_previously_used_fingerprints() -> Tuple[Set[str], List[Dict[str, Any]]]:
    cutoff = _get_ist_now() - dt.timedelta(hours=DEDUP_LOOKBACK_HOURS)
    entries: List[Dict[str, Any]] = []

    local_path = os.environ.get("USED_BULLETINS_FILE", "used_bulletins.json")
    if os.path.exists(local_path):
        try:
            with open(local_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    entries.extend(data)
        except Exception as e:
            print(f"[WARN] Could not read local {local_path}: {e}")

    token = os.environ.get("GITHUB_TOKEN", "").strip()
    repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    if token and repo:
        try:
            rel_url = f"https://api.github.com/repos/{repo}/releases/tags/latest-bulletin"
            req = urllib.request.Request(
                rel_url,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Accept": "application/vnd.github+json",
                    "User-Agent": "BrahminsTV-BulletinBuilder/3.5",
                },
            )
            with urllib.request.urlopen(req, timeout=8) as resp:
                rel_data = json.loads(resp.read().decode("utf-8"))
            for asset in rel_data.get("assets", []):
                if asset.get("name") == "used_bulletins.json" and asset.get("browser_download_url"):
                    areq = urllib.request.Request(
                        asset["browser_download_url"],
                        headers={"User-Agent": "BrahminsTV-BulletinBuilder/3.5"},
                    )
                    with urllib.request.urlopen(areq, timeout=8) as aresp:
                        remote_list = json.loads(aresp.read().decode("utf-8"))
                        if isinstance(remote_list, list):
                            entries.extend(remote_list)
                    break
        except Exception as e:
            print(f"[INFO] No prior used_bulletins.json in release yet: {e}")

    active_fps: Set[str] = set()
    kept_entries: List[Dict[str, Any]] = []
    for row in entries:
        if not isinstance(row, dict):
            continue
        fp = str(row.get("fp") or "").strip()
        used_at_str = str(row.get("used_at") or "").strip()
        keep = True
        if used_at_str:
            try:
                used_dt = dt.datetime.fromisoformat(used_at_str.replace("Z", "+00:00"))
                if used_dt.tzinfo is None:
                    used_dt = used_dt.replace(tzinfo=dt.timezone(dt.timedelta(hours=5, minutes=30)))
                if used_dt.astimezone(dt.timezone(dt.timedelta(hours=5, minutes=30))) < cutoff:
                    keep = False
            except Exception:
                pass
        if keep and fp:
            active_fps.add(fp)
            kept_entries.append({"fp": fp, "title": row.get("title", ""), "used_at": used_at_str})

    return active_fps, kept_entries


def save_used_fingerprints(selected_items: List[Dict[str, str]], prior_entries: List[Dict[str, Any]]) -> None:
    now_iso = _get_ist_now().isoformat()
    merged: Dict[str, Dict[str, Any]] = {}
    for row in prior_entries:
        if row.get("fp"):
            merged[row["fp"]] = row
    for it in selected_items:
        fp = _story_fingerprint(it["title"])
        merged[fp] = {"fp": fp, "title": it["title"][:120], "used_at": now_iso}

    out_list = list(merged.values())[-400:]
    out_path = os.environ.get("USED_BULLETINS_FILE", "used_bulletins.json")
    try:
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(out_list, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"[WARN] Could not write {out_path}: {e}")


def save_current_bulletin_cards(aired_items: List[Dict[str, str]]) -> None:
    if not BULLETIN_CARDS_JSON_PATH:
        return
    payload = {
        "generated_at": _get_ist_now().isoformat(),
        "count": len(aired_items),
        "cards": [
            {
                "position": idx + 1,
                "title": it.get("title", ""),
                "summary": it.get("summary", ""),
                "image_url": it.get("image_url", ""),
            }
            for idx, it in enumerate(aired_items)
        ],
    }
    try:
        with open(BULLETIN_CARDS_JSON_PATH, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        print(f"[INFO] Saved {len(aired_items)} aired bulletin cards to {BULLETIN_CARDS_JSON_PATH}")
    except Exception as e:
        print(f"[WARN] Could not write {BULLETIN_CARDS_JSON_PATH}: {e}")


def _resolve_time_window() -> Tuple[int, int, str]:
    slot = os.environ.get("BULLETIN_SLOT", "").strip().lower()
    slot_map = {
        "morning": (22, 5, "1st Bulletin (10 PM - 5 AM)"),
        "1st": (22, 5, "1st Bulletin (10 PM - 5 AM)"),
        "12pm": (5, 11, "12 PM Bulletin (5 AM - 11 AM)"),
        "noon": (5, 11, "12 PM Bulletin (5 AM - 11 AM)"),
        "5pm": (11, 16, "5 PM Bulletin (11 AM - 4 PM)"),
        "evening": (11, 16, "5 PM Bulletin (11 AM - 4 PM)"),
        "10pm": (16, 21, "10 PM Bulletin (4 PM - 9 PM)"),
        "night": (16, 21, "10 PM Bulletin (4 PM - 9 PM)"),
    }
    if slot in slot_map:
        return slot_map[slot]

    now_h = _get_ist_now().hour
    if now_h >= 22 or now_h < 5:
        return 22, 5, "1st Bulletin (10 PM - 5 AM)"
    if 5 <= now_h < 11:
        return 5, 11, "12 PM Bulletin (5 AM - 11 AM)"
    if 11 <= now_h < 16:
        return 11, 16, "5 PM Bulletin (11 AM - 4 PM)"
    return 16, 21, "10 PM Bulletin (4 PM - 9 PM)"


def _parse_item_datetime(row: Dict[str, Any]) -> Optional[dt.datetime]:
    ist = dt.timezone(dt.timedelta(hours=5, minutes=30))
    for key in (
        "published_at", "publishedAt", "pubDate", "pub_date",
        "created_at", "createdAt", "timestamp", "date", "time",
    ):
        val = row.get(key)
        if not val:
            continue
        if isinstance(val, (int, float)):
            try:
                ts = float(val)
                if ts > 1e12:
                    ts /= 1000.0
                return dt.datetime.fromtimestamp(ts, tz=ist)
            except Exception:
                continue
        s = str(val).strip()
        if not s:
            continue
        try:
            parsed = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=ist)
            return parsed.astimezone(ist)
        except Exception:
            pass
        for fmt in (
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%d %H:%M",
            "%d-%m-%Y %H:%M",
            "%d/%m/%Y %H:%M",
            "%d %b %Y, %I:%M %p",
            "%d %b %Y, %I:%M%p",
        ):
            try:
                return dt.datetime.strptime(s, fmt).replace(tzinfo=ist)
            except Exception:
                continue
    return None


def _age_hours(item: Dict[str, Any]) -> Optional[float]:
    dt_obj = item.get("_dt")
    if isinstance(dt_obj, dt.datetime):
        return max(0.0, (_get_ist_now() - dt_obj).total_seconds() / 3600.0)
    return None


def _hour_in_window(hour: int, start_h: int, end_h: int) -> bool:
    if start_h == end_h:
        return True
    if start_h < end_h:
        return start_h <= hour < end_h
    return hour >= start_h or hour < end_h


def _viral_score(item: Dict[str, Any], start_h: int, end_h: int, order_idx: int) -> float:
    score = 0.0
    dt_obj = item.get("_dt")
    age = _age_hours(item)

    if isinstance(dt_obj, dt.datetime) and age is not None:
        if _hour_in_window(dt_obj.hour, start_h, end_h):
            score += 60.0
        score += max(0.0, 24.0 - min(24.0, age * 3.0))

    text_blob = f"{item.get('title', '')} {item.get('summary', '')}".lower()
    for kw in VIRAL_KEYWORDS:
        if re.search(r"\b" + re.escape(kw) + r"\b", text_blob):
            score += 8.0

    score += max(0.0, 12.0 - (order_idx * 0.2))
    return score


def _extract_rows_from_payload(payload: Any) -> List[Dict[str, Any]]:
    if isinstance(payload, list):
        return [r for r in payload if isinstance(r, dict)]
    if isinstance(payload, dict):
        for key in ("top50", "top_50", "archive", "items", "records", "news", "data", "articles", "rows"):
            val = payload.get(key)
            if isinstance(val, list):
                return [r for r in val if isinstance(r, dict)]
        for v in payload.values():
            if isinstance(v, list) and v and isinstance(v[0], dict):
                return v
    return []


def _normalize_row(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    title = clean_display_text(
        row.get("title")
        or row.get("headline")
        or row.get("news_title")
        or row.get("subject")
        or row.get("Title")
        or row.get("Headline")
        or ""
    )
    if not title or len(title) < 8:
        return None

    if _is_non_news_item(title):
        print(f"[SKIP] Filtered non-news/stub item: {title}")
        return None

    summary = clean_display_text(
        row.get("summary")
        or row.get("description")
        or row.get("excerpt")
        or row.get("body")
        or title
    )
    image_url = clean_display_text(
        row.get("image_url")
        or row.get("imageUrl")
        or row.get("image")
        or row.get("thumbnail")
        or row.get("og_image")
        or ""
    )
    if image_url.startswith("//"):
        image_url = "https:" + image_url

    return {
        "title": title,
        "summary": summary[:220],
        "image_url": image_url if image_url.startswith("http") else "",
        "_dt": _parse_item_datetime(row),
    }


def _load_records_from_file(path: str) -> List[Dict[str, Any]]:
    with open(path, "r", encoding="utf-8") as f:
        if path.lower().endswith(".json"):
            data = json.load(f)
            return _extract_rows_from_payload(data)
        reader = csv.DictReader(f)
        return [dict(r) for r in reader]


def _resolve_top50_or_archive_url() -> str:
    explicit = (
        os.environ.get("TOP50_JSON_URL", "").strip()
        or os.environ.get("ARCHIVE_JSON_URL", "").strip()
        or os.environ.get("NEWS_FEED_URL", "").strip()
    )
    base_url = explicit or os.environ.get("APPS_SCRIPT_URL", "").strip()
    if not base_url:
        return ""

    parsed = urllib.parse.urlparse(base_url)
    qs = urllib.parse.parse_qs(parsed.query)
    if not explicit and "view" not in qs:
        qs["view"] = ["archive"]
    token = os.environ.get("BTV_ACCESS_TOKEN", "").strip()
    if token and "token" not in qs:
        qs["token"] = [token]

    new_query = urllib.parse.urlencode({k: v[0] for k, v in qs.items()})
    return urllib.parse.urlunparse(parsed._replace(query=new_query))


def _collect_unseen_candidates(
    raw_rows: List[Dict[str, Any]],
    used_set: Set[str],
    max_age_hours: float,
    ignore_used: bool = False,
    seed_fps: Optional[Set[str]] = None,
    seed_token_sets: Optional[List[Set[str]]] = None,
    seed_images: Optional[Set[str]] = None,
) -> List[Dict[str, Any]]:
    fresh_unseen: List[Dict[str, Any]] = []
    seen_in_run: Set[str] = set(seed_fps or set())
    seen_token_sets: List[Set[str]] = list(seed_token_sets or [])
    seen_images: Set[str] = set(seed_images or set())

    for r in raw_rows:
        norm = _normalize_row(r)
        if not norm:
            continue
        fp = _story_fingerprint(norm["title"])
        if fp in seen_in_run or (not ignore_used and fp in used_set):
            continue
        age = _age_hours(norm)
        if age is not None and age > max_age_hours:
            continue
        if _is_near_duplicate(norm["title"], seen_token_sets):
            continue
        item_copy = dict(norm)
        if item_copy["image_url"] and item_copy["image_url"] in seen_images:
            item_copy["image_url"] = ""

        seen_in_run.add(fp)
        seen_token_sets.append(_topic_tokens(item_copy["title"]))
        if item_copy["image_url"]:
            seen_images.add(item_copy["image_url"])
        fresh_unseen.append(item_copy)

    return fresh_unseen


def fetch_fresh_between_bulletins(
    target_limit: int = TARGET_MAX_ITEMS,
    used_fps: Optional[Set[str]] = None,
) -> List[Dict[str, str]]:
    start_h, end_h, slot_label = _resolve_time_window()
    used_set = used_fps or set()
    raw_rows: List[Dict[str, Any]] = []
    source_used = ""

    for env_key in ("TOP50_FILE", "ARCHIVE_FILE", "NEWS_ITEMS_FILE"):
        fpath = os.environ.get(env_key, "").strip()
        if fpath and os.path.exists(fpath):
            raw_rows = _load_records_from_file(fpath)
            source_used = fpath
            break

    if not raw_rows:
        for candidate in LOCAL_SOURCE_CANDIDATES:
            if os.path.exists(candidate):
                raw_rows = _load_records_from_file(candidate)
                source_used = candidate
                break

    if not raw_rows:
        feed_url = _resolve_top50_or_archive_url()
        if feed_url:
            try:
                req = urllib.request.Request(
                    feed_url,
                    headers={"User-Agent": "BrahminsTV-BulletinBuilder/3.5"},
                )
                with urllib.request.urlopen(req, timeout=12) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                raw_rows = _extract_rows_from_payload(payload)
                source_used = feed_url
            except Exception as e:
                print(f"[WARN] Top 50 / Archive fetch failed ({feed_url}): {e}")

    age_windows = [MAX_STORY_AGE_HOURS] + [
        step for step in FALLBACK_AGE_STEPS_HOURS if step > MAX_STORY_AGE_HOURS
    ]
    effective_age_hours = age_windows[0]
    collected: List[Dict[str, Any]] = []
    seen_fps: Set[str] = set()
    seen_tokens: List[Set[str]] = []
    seen_imgs: Set[str] = set()

    for window_h in age_windows:
        effective_age_hours = window_h
        batch = _collect_unseen_candidates(
            raw_rows,
            used_set,
            window_h,
            ignore_used=False,
            seed_fps=seen_fps,
            seed_token_sets=seen_tokens,
            seed_images=seen_imgs,
        )
        for it in batch:
            fp = _story_fingerprint(it["title"])
            if fp not in seen_fps:
                seen_fps.add(fp)
                seen_tokens.append(_topic_tokens(it["title"]))
                if it["image_url"]:
                    seen_imgs.add(it["image_url"])
                collected.append(it)
        if len(collected) >= target_limit:
            break
        if window_h > MAX_STORY_AGE_HOURS and batch:
            print(f"[INFO] Expanded age window to {window_h:.1f}h ({len(collected)}/{target_limit} unseen stories)")

    if len(collected) < target_limit and raw_rows:
        print("[INFO] Topping up unseen pool from top archive stories")
        extra = _collect_unseen_candidates(
            raw_rows,
            used_set,
            168.0,
            ignore_used=True,
            seed_fps=seen_fps,
            seed_token_sets=seen_tokens,
            seed_images=seen_imgs,
        )
        for it in extra:
            fp = _story_fingerprint(it["title"])
            if fp not in seen_fps:
                seen_fps.add(fp)
                seen_tokens.append(_topic_tokens(it["title"]))
                if it["image_url"]:
                    seen_imgs.add(it["image_url"])
                collected.append(it)
            if len(collected) >= target_limit * 2:
                break

    scored = sorted(
        [(_viral_score(it, start_h, end_h, idx), idx, it) for idx, it in enumerate(collected)],
        key=lambda t: (-t[0], t[1]),
    )
    selected = [t[2] for t in scored[:target_limit]]

    print(
        f"[INFO] Source: {source_used or 'NONE'} | Raw: {len(raw_rows)} | "
        f"MaxAge: {effective_age_hours:.1f}h | Fresh unseen pool: {len(collected)} | "
        f"Window: {slot_label} | Candidates: {len(selected)}"
    )
    return [{"title": it["title"], "summary": it["summary"], "image_url": it["image_url"]} for it in selected]


def generate_clean_fallback_visual(story_num: int, pw: int, ph: int) -> Image.Image:
    themes = [
        ((16, 22, 46), (48, 16, 28), (218, 172, 66)),
        ((20, 16, 44), (16, 44, 62), (225, 182, 74)),
        ((36, 15, 24), (18, 24, 52), (212, 164, 58)),
    ]
    c_top, c_bot, gold = themes[(max(1, story_num) - 1) % len(themes)]
    card = Image.new("RGB", (pw, ph), c_top)
    draw = ImageDraw.Draw(card)

    for y in range(ph):
        ratio = y / max(1, ph - 1)
        r = int(c_top[0] * (1 - ratio) + c_bot[0] * ratio)
        g = int(c_top[1] * (1 - ratio) + c_bot[1] * ratio)
        b = int(c_top[2] * (1 - ratio) + c_bot[2] * ratio)
        draw.line([(0, y), (pw, y)], fill=(r, g, b), width=1)

    bar_w = 148
    bar_x = (pw - bar_w) // 2
    bar_y = ph // 2 - 2
    draw.rectangle([bar_x, bar_y, bar_x + bar_w, bar_y + 4], fill=gold)
    return card


def load_story_photo(image_url: str, story_num: int) -> Image.Image:
    px1, py1, px2, py2 = SLOT_PHOTO
    pw, ph = px2 - px1, py2 - py1

    if image_url:
        try:
            req = urllib.request.Request(
                image_url,
                headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                    "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
                },
            )
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = resp.read()
            img = Image.open(io.BytesIO(data)).convert("RGB")
            if img.width >= 200 and img.height >= 120:
                return img
        except Exception as e:
            print(f"[WARN] Image load failed for story {story_num}: {e}")

    return generate_clean_fallback_visual(story_num, pw, ph)


def fit_cover(img: Image.Image, box_w: int, box_h: int) -> Image.Image:
    src_w, src_h = img.size
    scale = max(box_w / src_w, box_h / src_h)
    nw = max(1, int(round(src_w * scale)))
    nh = max(1, int(round(src_h * scale)))
    return img.convert("RGB").resize((nw, nh), Image.Resampling.BICUBIC)


def wrap_lines_clean(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont,
    max_w: int,
    max_lines: int = 4,
) -> List[str]:
    words = text.strip().split()
    if not words:
        return []
    lines: List[str] = []
    cur = ""
    for w in words:
        candidate = (cur + " " + w).strip()
        bbox = draw.textbbox((0, 0), candidate, font=font)
        if (bbox[2] - bbox[0]) <= max_w:
            cur = candidate
        else:
            if cur:
                lines.append(cur)
            cur = w
            if len(lines) >= max_lines:
                break
    if cur and len(lines) < max_lines:
        lines.append(cur)
    return lines


def build_headline_card(
    headline: str,
    story_num: Optional[int],
    total_stories: Optional[int],
    badge_text: Optional[str] = None,
) -> Image.Image:
    nx1, ny1, nx2, ny2 = SLOT_NEWS
    box_w, box_h = nx2 - nx1, ny2 - ny1
    card = Image.new("RGBA", (box_w, box_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(card)

    pad_x = 24
    top_margin = 44
    bottom_margin = 16
    inner_w = box_w - pad_x * 2
    inner_h = box_h - top_margin - bottom_margin

    counter_font = load_font(15)
    if badge_text:
        counter_txt = badge_text
    elif story_num is not None and total_stories is not None:
        counter_txt = f"{story_num:02d} / {total_stories:02d}"
    else:
        counter_txt = ""

    if counter_txt:
        cbbox = draw.textbbox((0, 0), counter_txt, font=counter_font)
        cw = cbbox[2] - cbbox[0]
        draw.text((box_w - cw - 18, 12), counter_txt, font=counter_font, fill=(245, 200, 75, 255))

    headline_clean = clean_display_text(headline)
    chosen_size = 27
    chosen_font = load_font(chosen_size)
    chosen_lines = wrap_lines_clean(draw, headline_clean, chosen_font, inner_w, max_lines=4)

    for sz in [27, 25, 23, 20]:
        f = load_font(sz)
        lines = wrap_lines_clean(draw, headline_clean, f, inner_w, max_lines=4)
        line_step = sz + 7
        if len(lines) * line_step <= inner_h:
            chosen_size = sz
            chosen_font = f
            chosen_lines = lines
            break

    line_step = chosen_size + 7
    total_text_h = len(chosen_lines) * line_step
    start_y = top_margin + max(0, (inner_h - total_text_h) // 2)

    for idx, line in enumerate(chosen_lines):
        bbox = draw.textbbox((0, 0), line, font=chosen_font)
        lw = bbox[2] - bbox[0]
        lx = (box_w - lw) // 2
        ly = start_y + idx * line_step
        draw.text((lx + 2, ly + 2), line, font=chosen_font, fill=(0, 0, 0, 235))
        draw.text((lx, ly), line, font=chosen_font, fill=(255, 255, 255, 255))

    return card


def render_frame_fast(
    base_template: Image.Image,
    base_photo: Image.Image,
    headline_card: Image.Image,
    progress: float,
    direction: int,
) -> bytes:
    t = max(0.0, min(1.0, progress))
    ease = 0.5 - 0.5 * math.cos(math.pi * t)

    frame = base_template.copy()

    px1, py1, px2, py2 = SLOT_PHOTO
    pw, ph = px2 - px1, py2 - py1
    zoom = 1.0 + 0.10 * ease
    zw = max(pw, int(round(base_photo.width * zoom)))
    zh = max(ph, int(round(base_photo.height * zoom)))
    zoomed = base_photo.resize((zw, zh), Image.Resampling.BILINEAR)

    max_dx = max(0, zw - pw)
    max_dy = max(0, zh - ph)
    pan_t = ease if direction >= 0 else (1.0 - ease)
    crop_x = int(round(max_dx * pan_t))
    crop_y = int(round(max_dy * 0.5 * (1.0 - ease)))
    crop_box = zoomed.crop((crop_x, crop_y, crop_x + pw, crop_y + ph)).convert("RGBA")
    frame.paste(crop_box, (px1, py1))

    nx1, ny1, nx2, ny2 = SLOT_NEWS
    enter_t = min(1.0, t / 0.14)
    slide_ease = 1.0 - (1.0 - enter_t) ** 3
    offset_x = int(round((1.0 - slide_ease) * 60))
    box_w, box_h = nx2 - nx1, ny2 - ny1
    visible_card = headline_card.crop((0, 0, max(1, box_w - offset_x), box_h))
    frame.alpha_composite(visible_card, (nx1 + offset_x, ny1))

    return frame.convert("RGB").tobytes()


def probe_duration_seconds(media_path: str) -> float:
    try:
        out = subprocess.check_output(
            [
                "ffprobe", "-v", "error", "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1", media_path,
            ],
            stderr=subprocess.DEVNULL,
        ).decode().strip()
        return float(out)
    except Exception:
        return 0.0


async def _fetch_edge_tts_with_retry(
    text: str,
    primary_voice: str,
    rate: str,
    pitch: str,
    out_mp3: str,
) -> None:
    fallback_voice = "en-IN-PrabhatNeural" if primary_voice == "en-IN-NeerjaNeural" else "en-IN-NeerjaNeural"
    attempts = [
        (primary_voice, rate, pitch),
        (primary_voice, "+0%", "+0Hz"),
        (fallback_voice, "+0%", "+0Hz"),
    ]
    last_err: Optional[Exception] = None
    for idx_a, (v_name, v_rate, v_pitch) in enumerate(attempts):
        try:
            if os.path.exists(out_mp3):
                os.remove(out_mp3)
            comm = edge_tts.Communicate(text=text, voice=v_name, rate=v_rate, pitch=v_pitch)
            await comm.save(out_mp3)
            if os.path.exists(out_mp3) and os.path.getsize(out_mp3) > 200:
                return
        except Exception as exc:
            last_err = exc
            if idx_a < len(attempts) - 1:
                await asyncio.sleep(0.5 * (idx_a + 1))
    raise RuntimeError(f"edge-tts failed after retries: {last_err}")


def synthesize_padded_segment_wav(
    spoken_text: str,
    out_wav: str,
    voice_idx: int,
    seg_tag: str,
    workdir: str,
    tail_pad_sec: float = SEGMENT_TAIL_PAD_SEC,
) -> Tuple[float, int]:
    """
    Synthesizes neural speech using one of the 5 voice profiles, appends exact
    silence padding, and snaps segment duration to an exact multiple of FPS frames.
    """
    voice_cfg = FIVE_VOICE_ROSTER[voice_idx % len(FIVE_VOICE_ROSTER)]
    raw_mp3 = os.path.join(workdir, f"{seg_tag}_edge.mp3")
    raw_wav = os.path.join(workdir, f"{seg_tag}_raw.wav")

    asyncio.run(
        _fetch_edge_tts_with_retry(
            text=spoken_text,
            primary_voice=str(voice_cfg["voice"]),
            rate=str(voice_cfg["rate"]),
            pitch=str(voice_cfg["pitch"]),
            out_mp3=raw_mp3,
        )
    )

    subprocess.run(
        ["ffmpeg", "-y", "-i", raw_mp3, "-ar", "44100", "-ac", "1", raw_wav],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=True,
    )

    speech_dur = probe_duration_seconds(raw_wav)
    if speech_dur <= 0.3:
        raise RuntimeError(f"Failed to synthesize audio for {seg_tag} ({voice_cfg['id']})")

    target_dur = max(2.2, speech_dur + tail_pad_sec)
    num_frames = int(math.ceil(target_dur * FPS))
    exact_dur = num_frames / float(FPS)

    subprocess.run(
        [
            "ffmpeg", "-y",
            "-i", raw_wav,
            "-af", f"apad=whole_dur={exact_dur:.6f}",
            "-ar", "44100",
            "-ac", "1",
            out_wav,
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=True,
    )
    return exact_dur, num_frames


def render_segment_video_only(
    base_template: Image.Image,
    photo_rgb: Image.Image,
    headline: str,
    num_frames: int,
    workdir: str,
    seg_tag: str,
    direction: int,
    story_num: Optional[int] = None,
    total_stories: Optional[int] = None,
    badge_text: Optional[str] = None,
) -> str:
    seg_mp4 = os.path.join(workdir, f"{seg_tag}_vid.mp4")
    px1, py1, px2, py2 = SLOT_PHOTO
    base_photo = fit_cover(photo_rgb, px2 - px1, py2 - py1)
    headline_card = build_headline_card(
        headline=headline,
        story_num=story_num,
        total_stories=total_stories,
        badge_text=badge_text,
    )

    proc = subprocess.Popen(
        [
            "ffmpeg", "-y",
            "-f", "rawvideo",
            "-vcodec", "rawvideo",
            "-s", f"{W}x{H}",
            "-pix_fmt", "rgb24",
            "-r", str(FPS),
            "-i", "-",
            "-frames:v", str(num_frames),
            "-c:v", "libx264",
            "-preset", "medium",
            "-crf", "26",
            "-b:v", "1100k",
            "-maxrate", "1400k",
            "-bufsize", "2200k",
            "-pix_fmt", "yuv420p",
            seg_mp4,
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )

    assert proc.stdin is not None
    try:
        for f_idx in range(num_frames):
            progress = f_idx / max(1, num_frames - 1)
            proc.stdin.write(render_frame_fast(base_template, base_photo, headline_card, progress, direction))
    except BrokenPipeError:
        err_out = proc.stderr.read().decode(errors="replace") if proc.stderr else ""
        proc.wait()
        raise RuntimeError(f"FFmpeg pipe closed early on {seg_tag}: {err_out[-600:]}")
    finally:
        if proc.stdin and not proc.stdin.closed:
            proc.stdin.close()

    err_out = proc.stderr.read().decode(errors="replace") if proc.stderr else ""
    if proc.stderr:
        proc.stderr.close()
    ret = proc.wait()
    if ret != 0:
        raise RuntimeError(f"FFmpeg failed on {seg_tag} (code {ret}): {err_out[-600:]}")

    return seg_mp4


def assemble_master_bulletin(
    video_segments: List[str],
    wav_segments: List[str],
    out_mp4: str,
    workdir: str,
) -> None:
    vid_list = os.path.join(workdir, "vid_concat.txt")
    with open(vid_list, "w", encoding="utf-8") as f:
        for vp in video_segments:
            f.write(f"file '{vp}'\n")

    wav_list = os.path.join(workdir, "wav_concat.txt")
    with open(wav_list, "w", encoding="utf-8") as f:
        for wp in wav_segments:
            f.write(f"file '{wp}'\n")

    full_wav = os.path.join(workdir, "full_narration.wav")
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "concat",
            "-safe", "0",
            "-i", wav_list,
            "-c", "copy",
            full_wav,
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=True,
    )

    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "concat",
            "-safe", "0",
            "-i", vid_list,
            "-i", full_wav,
            "-c:v", "copy",
            "-c:a", "aac",
            "-ar", "44100",
            "-ac", "1",
            "-b:a", "96k",
            "-shortest",
            "-movflags", "+faststart",
            out_mp4,
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=True,
    )


def main() -> None:
    if not os.path.exists(TEMPLATE_PATH):
        raise FileNotFoundError(f"Missing studio template: {TEMPLATE_PATH}")

    base_template = Image.open(TEMPLATE_PATH).convert("RGBA").resize((W, H), Image.Resampling.LANCZOS)
    used_fps, prior_entries = load_previously_used_fingerprints()
    candidates = fetch_fresh_between_bulletins(target_limit=TARGET_MAX_ITEMS, used_fps=used_fps)

    if not candidates:
        raise RuntimeError(
            "No usable news items found in archive feed."
        )

    output_path = os.environ.get("OUTPUT_MP4_PATH", "top25-latest.mp4")
    px1, py1, px2, py2 = SLOT_PHOTO
    pw, ph = px2 - px1, py2 - py1

    with tempfile.TemporaryDirectory() as tmpdir:
        voice_cursor = 0
        ist_stamp = _format_ist_timestamp()

        # 1) Dedicated Opening segment starting with IST date/time + 1.10s pause before Story 01
        opening_wav = os.path.join(tmpdir, "seg_opening.wav")
        opening_spoken = expand_for_tts(f"{ist_stamp}. Top news stories right now on Brahmins TV.")
        opening_dur, opening_frames = synthesize_padded_segment_wav(
            spoken_text=opening_spoken,
            out_wav=opening_wav,
            voice_idx=voice_cursor,
            seg_tag="opening",
            workdir=tmpdir,
            tail_pad_sec=OPENING_PAUSE_SEC,
        )
        voice_cursor += 1

        # 2) Pre-synthesize Closing segment so its exact duration is reserved inside 165s
        closing_wav = os.path.join(tmpdir, "seg_closing.wav")
        closing_spoken = expand_for_tts(CLOSING_SPOKEN_TEXT)
        closing_dur, closing_frames = synthesize_padded_segment_wav(
            spoken_text=closing_spoken,
            out_wav=closing_wav,
            voice_idx=voice_cursor,
            seg_tag="closing",
            workdir=tmpdir,
            tail_pad_sec=SEGMENT_TAIL_PAD_SEC,
        )
        voice_cursor += 1

        story_budget_sec = max(10.0, TARGET_MAX_SECONDS - opening_dur - closing_dur)
        planned_stories: List[Dict[str, Any]] = []
        stories_sec = 0.0

        for idx, item in enumerate(candidates):
            spoken = expand_for_tts(f"{item['title']}.")
            wav_path = os.path.join(tmpdir, f"seg_story_{idx:02d}.wav")
            exact_dur, num_frames = synthesize_padded_segment_wav(
                spoken_text=spoken,
                out_wav=wav_path,
                voice_idx=voice_cursor,
                seg_tag=f"story_{idx:02d}",
                workdir=tmpdir,
                tail_pad_sec=SEGMENT_TAIL_PAD_SEC,
            )
            voice_cursor += 1

            if planned_stories and (stories_sec + exact_dur) > story_budget_sec:
                break

            stories_sec += exact_dur
            planned_stories.append(
                {
                    "idx": idx,
                    "item": item,
                    "wav_path": wav_path,
                    "exact_dur": exact_dur,
                    "num_frames": num_frames,
                }
            )

        total_aired = len(planned_stories)
        planned_total_sec = opening_dur + stories_sec + closing_dur
        print(
            f"[INFO] Locked {total_aired} stories + opening + closing = "
            f"{planned_total_sec:.2f}s (<= {TARGET_MAX_SECONDS:.0f}s)"
        )

        # Preload story photos once so Opening and Closing can reuse 1st and last story images
        story_photos: List[Image.Image] = []
        for pos, seg_info in enumerate(planned_stories):
            story_photos.append(load_story_photo(seg_info["item"]["image_url"], pos + 1))

        video_segments: List[str] = []
        wav_segments: List[str] = []
        aired_items: List[Dict[str, str]] = []

        # Render Opening segment starting with IST date/time using 1st news story photo
        opening_photo = story_photos[0] if story_photos else generate_clean_fallback_visual(1, pw, ph)
        opening_vid = render_segment_video_only(
            base_template=base_template,
            photo_rgb=opening_photo,
            headline=f"{ist_stamp} — Top News Stories Right Now",
            num_frames=opening_frames,
            workdir=tmpdir,
            seg_tag="opening",
            direction=1,
            badge_text="OPENING",
        )
        video_segments.append(opening_vid)
        wav_segments.append(opening_wav)

        # Render Story segments
        for pos, seg_info in enumerate(planned_stories):
            story_num = pos + 1
            item = seg_info["item"]
            photo = story_photos[pos]
            vid_path = render_segment_video_only(
                base_template=base_template,
                photo_rgb=photo,
                headline=item["title"],
                num_frames=seg_info["num_frames"],
                workdir=tmpdir,
                seg_tag=f"story_{seg_info['idx']:02d}",
                direction=1 if (pos % 2 == 0) else -1,
                story_num=story_num,
                total_stories=total_aired,
            )
            video_segments.append(vid_path)
            wav_segments.append(seg_info["wav_path"])
            aired_items.append(item)

        # Render Closing segment at the end using last news story photo
        closing_photo = story_photos[-1] if story_photos else generate_clean_fallback_visual(2, pw, ph)
        closing_vid = render_segment_video_only(
            base_template=base_template,
            photo_rgb=closing_photo,
            headline=CLOSING_HEADLINE_TEXT,
            num_frames=closing_frames,
            workdir=tmpdir,
            seg_tag="closing",
            direction=-1,
            badge_text="CLOSING",
        )
        video_segments.append(closing_vid)
        wav_segments.append(closing_wav)

        assemble_master_bulletin(video_segments, wav_segments, output_path, tmpdir)
        save_current_bulletin_cards(aired_items)
        save_used_fingerprints(aired_items, prior_entries)

        final_dur = probe_duration_seconds(output_path)
        size_mb = os.path.getsize(output_path) / (1024 * 1024) if os.path.exists(output_path) else 0.0
        print(f"[SUCCESS] Built {output_path} ({total_aired} stories, {final_dur:.2f}s, {size_mb:.1f} MB)")


if __name__ == "__main__":
    main()
