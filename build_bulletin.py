#!/usr/bin/env python3
"""
============================================================================
BRAHMINS TV — VIRAL VISUAL-TREAT BULLETIN BUILDER (build_bulletin.py)
============================================================================
MANDATORY CODE GENERATION & MAINTENANCE RULES:
  1. ZERO DUMMY 8-SECOND PLACEHOLDER VIDEOS: Never generate a generic
     fallback card when real news stories are unavailable; exit cleanly (0)
     without writing a dummy MP4 so nothing fake ever posts.
  2. EVERY CARD MUST HAVE A REAL IMAGE: Resolve direct image URLs, Google
     Drive links, and Brahmins TV news-shot-image endpoints; skip any story
     whose image fails to download so every card delivers a visual treat.
  3. DYNAMIC TOP-N TITLE: Automatically name the bulletin TOP 25, TOP 20, or
     TOP {N} based on the exact count of finalized flash news items (up to 25).
============================================================================
"""

import asyncio
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

IST = timezone(timedelta(hours=5, minutes=30))
BULLETIN_WINDOW_HOURS = float(os.getenv("BULLETIN_WINDOW_HOURS", "14.0"))
MAX_EVENT_AGE_HOURS = float(os.getenv("MAX_EVENT_AGE_HOURS", "24.0"))
TARGET_MAX_ITEMS = int(os.getenv("TARGET_MAX_ITEMS", "25"))
WIDTH = 720
HEIGHT = 1280
FPS = 24
VIDEO_CRF = os.getenv("VIDEO_CRF", "27")
VIDEO_MAXRATE = os.getenv("VIDEO_MAXRATE", "1400k")
VIDEO_BUFSIZE = os.getenv("VIDEO_BUFSIZE", "2800k")
AUDIO_BITRATE = os.getenv("AUDIO_BITRATE", "96k")
OUTPUT_MP4 = os.getenv("OUTPUT_MP4", "top25-latest.mp4")
MANIFEST_FILE = os.getenv("MANIFEST_FILE", "top25_current_bulletin.json")
USED_HEADLINES_FILE = os.getenv("USED_HEADLINES_FILE", "used_bulletins.json")
TOP50_FILE = os.getenv("TOP50_FILE", "top50_latest.json")
ARCHIVE_FILE = os.getenv("ARCHIVE_FILE", "news_archive.json")
NEWS_ITEMS_FILE = os.getenv("NEWS_ITEMS_FILE", "news_items.json")
ARCHIVE_FEED_URL = os.getenv("ARCHIVE_FEED_URL", "").strip()

DEFAULT_FEED_URLS = [
    "https://www.brahminstv.com/top50_latest.json",
    "https://www.brahminstv.com/news_archive.json",
    "https://www.brahminstv.com/api/news-archive",
    "https://www.brahminstv.com/api/news",
]

VOICES = [
    os.getenv("TTS_VOICE_1", "en-IN-NeerjaNeural"),
    os.getenv("TTS_VOICE_2", "en-IN-PrabhatNeural"),
    os.getenv("TTS_VOICE_3", "en-GB-SoniaNeural"),
    os.getenv("TTS_VOICE_4", "en-US-AriaNeural"),
    os.getenv("TTS_VOICE_5", "en-US-GuyNeural"),
]

# Broadcast visual-treat palettes inspired by high-impact TV news graphics
BROADCAST_STYLES = [
    {
        "mode": "split_studio",
        "bg": (16, 12, 22),
        "panel": (92, 16, 24),
        "badge_bg": (225, 29, 46),
        "badge_fg": (255, 255, 255),
        "accent": (255, 204, 0),
        "accent_fg": (15, 15, 15),
    },
    {
        "mode": "full_bleed_poster",
        "bg": (10, 14, 26),
        "panel": (14, 20, 38),
        "badge_bg": (255, 196, 0),
        "badge_fg": (12, 12, 12),
        "accent": (239, 68, 68),
        "accent_fg": (255, 255, 255),
    },
    {
        "mode": "live_lower_third",
        "bg": (12, 18, 30),
        "panel": (15, 23, 42),
        "badge_bg": (220, 38, 38),
        "badge_fg": (255, 255, 255),
        "accent": (56, 189, 248),
        "accent_fg": (10, 15, 25),
    },
]

VIRAL_KEYWORDS = {
    "historic": 15,
    "world record": 17,
    "championship": 15,
    "champion": 14,
    "gold": 12,
    "final": 11,
    "win": 10,
    "wins": 10,
    "victory": 12,
    "breakthrough": 14,
    "massive": 11,
    "shock": 12,
    "breaking": 12,
    "alert": 11,
    "live": 9,
    "launch": 9,
    "india": 9,
    "chennai": 8,
    "tamil nadu": 8,
    "billion": 10,
    "crore": 9,
    "first time": 14,
}

BORING_PENALTY_TERMS = [
    "tender",
    "corrigendum",
    "gazette",
    "routine",
    "committee meeting",
    "transferred",
    "posting orders",
    "minutes of",
    "advisory issued",
]


def now_ist() -> datetime:
    return datetime.now(IST)


def slot_label_ist(dt: datetime) -> str:
    return "MORNING" if dt.hour < 13 else "EVENING"


def parse_dt(val) -> datetime | None:
    if not val:
        return None
    if isinstance(val, (int, float)):
        try:
            ts = float(val)
            if ts > 1e12:
                ts /= 1000.0
            return datetime.fromtimestamp(ts, tz=IST)
        except Exception:
            return None
    s = str(val).strip()
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=IST)
        return dt.astimezone(IST)
    except Exception:
        pass
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%d-%m-%Y %H:%M",
        "%a, %d %b %Y %H:%M:%S %z",
    ):
        try:
            dt = datetime.strptime(s, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=IST)
            return dt.astimezone(IST)
        except Exception:
            continue
    return None


def extract_event_dt(row: dict, pub_dt: datetime | None, ref_dt: datetime) -> tuple[datetime | None, bool]:
    for key in ("event_at", "event_time", "event_date", "occurred_at", "match_time"):
        dt = parse_dt(row.get(key))
        if dt:
            return dt, True
    text = f"{row.get('title', '')} {row.get('summary', '')} {row.get('description', '')}"
    m_yr = re.search(r"\b(20\d{2})\b", text)
    if m_yr:
        yr = int(m_yr.group(1))
        if yr < ref_dt.year - 1:
            return datetime(yr, 1, 1, tzinfo=IST), True
    return pub_dt, False


def clean_text(text: str) -> str:
    if not text:
        return ""
    s = re.sub(r"<[^>]+>", " ", str(text))
    s = re.sub(r"\s+", " ", s).strip()
    replacements = {
        "Ballari": "Bellary",
        "Mysuru": "Mysore",
        "Bengaluru": "Bangalore",
    }
    for k, v in replacements.items():
        s = re.sub(rf"\b{re.escape(k)}\b", v, s)
    return s


def load_json_safe(path: str, default):
    if not path or not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save_json_safe(path: str, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def _extract_list_from_payload(payload) -> list:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for k in ("items", "articles", "news", "data", "records", "stories", "results"):
            if isinstance(payload.get(k), list):
                return payload[k]
    return []


def _extract_drive_id(url: str) -> str:
    s = str(url or "").strip()
    if not s:
        return ""
    m1 = re.search(r"/d/([a-zA-Z0-9_-]+)", s)
    if m1:
        return m1.group(1)
    m2 = re.search(r"[?&]id=([a-zA-Z0-9_-]+)", s)
    if m2:
        return m2.group(1)
    return ""


def _build_image_candidates(r: dict, story_id: str) -> list[str]:
    candidates = []
    if story_id and re.match(r"^BTV-", story_id, re.I):
        candidates.append(f"https://www.brahminstv.com/news-shot-image/?storyKey={quote(story_id)}")

    raw_urls = [
        r.get("image"),
        r.get("image_url"),
        r.get("imageUrl"),
        r.get("urlToImage"),
        r.get("thumbnail"),
        r.get("img"),
        r.get("instagram_image_url"),
    ]
    for raw in raw_urls:
        u = str(raw or "").strip()
        if not u:
            continue
        drive_id = _extract_drive_id(u)
        if drive_id:
            for d_url in (
                f"https://lh3.googleusercontent.com/d/{drive_id}",
                f"https://drive.google.com/uc?export=download&id={drive_id}",
            ):
                if d_url not in candidates:
                    candidates.append(d_url)
        if u not in candidates:
            candidates.append(u)
    return candidates


def _normalize_record(idx: int, r: dict, ref_dt: datetime) -> dict | None:
    if not isinstance(r, dict):
        return None
    title = clean_text(r.get("title") or r.get("headline") or r.get("name") or "")
    if len(title) < 8:
        return None
    summary = clean_text(
        r.get("summary") or r.get("description") or r.get("content") or r.get("excerpt") or title
    )
    pub_dt = parse_dt(
        r.get("published_at") or r.get("pubDate") or r.get("published") or r.get("created_at") or r.get("date")
    )
    event_dt, event_verified = extract_event_dt(r, pub_dt, ref_dt)
    event_age_h = max(0.0, (ref_dt - event_dt).total_seconds() / 3600.0) if event_dt else 6.0
    pub_age_h = max(0.0, (ref_dt - pub_dt).total_seconds() / 3600.0) if pub_dt else event_age_h
    story_id = str(r.get("id") or r.get("story_id") or r.get("newsId") or r.get("guid") or r.get("url") or f"BTV-{idx + 1}")
    img_candidates = _build_image_candidates(r, story_id)
    category = clean_text(r.get("category") or r.get("section") or r.get("tag") or "BREAKING NEWS").upper()
    return {
        "story_id": story_id,
        "title": title,
        "summary": summary,
        "category": category,
        "image_url": img_candidates[0] if img_candidates else "",
        "image_candidates": img_candidates,
        "published_at": pub_dt.isoformat() if pub_dt else "",
        "event_at": event_dt.isoformat() if event_dt else "",
        "event_verified": event_verified,
        "pub_age_hours": round(pub_age_h, 2),
        "event_age_hours": round(event_age_h, 2),
    }


def fetch_published_pool(ref_dt: datetime) -> list[dict]:
    records = []
    for path in (TOP50_FILE, ARCHIVE_FILE, NEWS_ITEMS_FILE):
        raw = load_json_safe(path, None)
        extracted = _extract_list_from_payload(raw)
        if extracted:
            print(f"[FILE] Loaded {len(extracted)} entries from {path}")
            records.extend(extracted)

    urls = []
    for u in ([ARCHIVE_FEED_URL] + DEFAULT_FEED_URLS):
        u = (u or "").strip()
        if u and u not in urls:
            urls.append(u)

    for url in urls:
        try:
            req = Request(url, headers={"User-Agent": "BTV-Bulletin/2.0", "Accept": "application/json"})
            with urlopen(req, timeout=15) as resp:
                raw_txt = resp.read().decode("utf-8", errors="ignore").strip()
                if not raw_txt:
                    continue
                payload = json.loads(raw_txt)
                extracted = _extract_list_from_payload(payload)
                if extracted:
                    records.extend(extracted)
                    print(f"[FEED] Loaded {len(extracted)} raw entries from {url}")
        except Exception as exc:
            print(f"[FEED] Skipped {url}: {exc}")

    all_normalized = []
    seen_ids = set()
    for idx, r in enumerate(records):
        norm = _normalize_record(idx, r, ref_dt)
        if norm and norm["story_id"] not in seen_ids:
            seen_ids.add(norm["story_id"])
            all_normalized.append(norm)

    recent_filtered = [
        it
        for it in all_normalized
        if it["pub_age_hours"] <= BULLETIN_WINDOW_HOURS and it["event_age_hours"] <= MAX_EVENT_AGE_HOURS
    ]
    if len(recent_filtered) >= 5:
        return recent_filtered

    print(
        f"[INFO] Recent window had {len(recent_filtered)} items; widening pool to {len(all_normalized)} available stories."
    )
    return all_normalized


def normalize_key(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9]{3,}", text.lower())
    stop = {"the", "and", "for", "with", "from", "that", "this", "after", "over", "into", "news", "india"}
    return {w for w in words if w not in stop}


def is_duplicate_story(candidate: dict, selected: list[dict]) -> bool:
    c_tokens = normalize_key(f"{candidate['title']} {candidate['summary']}")
    if not c_tokens:
        return True
    for s in selected:
        if s["story_id"] == candidate["story_id"]:
            return True
        s_tokens = normalize_key(f"{s['title']} {s['summary']}")
        if not s_tokens:
            continue
        overlap = len(c_tokens & s_tokens) / max(1, min(len(c_tokens), len(s_tokens)))
        if overlap >= 0.55:
            return True
    return False


def score_story(item: dict) -> float:
    blob = f"{item['title']} {item['summary']}".lower()
    score = 40.0
    age_h = item["event_age_hours"]
    score += max(0.0, 25.0 * (1.0 - (age_h / max(1.0, MAX_EVENT_AGE_HOURS))))
    kw_pts = 0.0
    for kw, pts in VIRAL_KEYWORDS.items():
        if re.search(rf"\b{re.escape(kw)}\b", blob):
            kw_pts += pts
    score += min(30.0, kw_pts)
    if item.get("image_candidates"):
        score += 15.0
    for term in BORING_PENALTY_TERMS:
        if term in blob:
            score -= 18.0
    return round(score, 2)


def make_viral_title(item: dict, is_hook: bool, slot_name: str, dt: datetime) -> str:
    base = re.sub(r"\s*[-|–]\s*[A-Za-z0-9 .&]+$", "", item["title"]).strip()
    words = base.split()
    if len(words) > 12:
        base = " ".join(words[:12]) + "..."
    if is_hook:
        return f"BREAKING: {base.upper()}"
    return base


def build_narration_script(item: dict, is_hook: bool, slot_name: str, total_count: int) -> str:
    t = item["title"].rstrip(".!?")
    s = item["summary"].rstrip(".!?")
    if s.lower() == t.lower() or len(s) < len(t) + 10:
        body = f"{t}. Stay tuned to Brahmins TV for live updates."
    else:
        body = f"{t}. {s}."
    if is_hook:
        return f"Welcome to Brahmins TV Top {total_count} {slot_name.lower()} viral news update. Leading right now: {body}"
    return body


def load_font(size: int, bold: bool = False):
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
        if bold
        else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "C:/Windows/Fonts/arialbd.ttf" if bold else "C:/Windows/Fonts/arial.ttf",
    ]
    for p in candidates:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                pass
    return ImageFont.load_default()


def wrap_text_all_words(draw: ImageDraw.ImageDraw, text: str, font, max_width: int) -> list[str]:
    words = text.split()
    if not words:
        return []
    lines = []
    current = words[0]
    for w in words[1:]:
        test = f"{current} {w}"
        bbox = draw.textbbox((0, 0), test, font=font)
        if (bbox[2] - bbox[0]) <= max_width:
            current = test
        else:
            lines.append(current)
            current = w
    lines.append(current)
    return lines


def download_best_image(candidates: list[str], out_path: str) -> str:
    for url in candidates:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https"):
            continue
        try:
            req = Request(url, headers={"User-Agent": "Mozilla/5.0 BTV-VisualBot/2.0"})
            with urlopen(req, timeout=12) as resp:
                ctype = (resp.headers.get("Content-Type") or "").lower()
                if "image" not in ctype and not parsed.path.lower().endswith(
                    (".jpg", ".jpeg", ".png", ".webp")
                ):
                    continue
                data = resp.read()
                if len(data) < 4000:
                    continue
                with open(out_path, "wb") as f:
                    f.write(data)
            with Image.open(out_path) as im:
                im.verify()
            with Image.open(out_path) as im2:
                if im2.width < 160 or im2.height < 160:
                    continue
            return url
        except Exception:
            continue
    return ""


def _fit_cover_image(im: Image.Image, target_w: int, target_h: int) -> Image.Image:
    src_ratio = im.width / max(1, im.height)
    tgt_ratio = target_w / max(1, target_h)
    if src_ratio > tgt_ratio:
        new_h = target_h
        new_w = max(1, int(new_h * src_ratio))
    else:
        new_w = target_w
        new_h = max(1, int(new_w / max(0.01, src_ratio)))
    resized = im.resize((new_w, new_h), Image.Resampling.LANCZOS)
    left = max(0, (new_w - target_w) // 2)
    top = max(0, (new_h - target_h) // 4)
    return resized.crop((left, top, left + target_w, top + target_h))


def _apply_bottom_gradient(canvas: Image.Image, start_y: int, end_y: int, color: tuple[int, int, int]):
    overlay = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)
    span = max(1, end_y - start_y)
    for y in range(start_y, end_y):
        ratio = (y - start_y) / span
        alpha = int(min(245, (ratio ** 1.35) * 245))
        odraw.line([(0, y), (WIDTH, y)], fill=(color[0], color[1], color[2], alpha))
    merged = Image.alpha_composite(canvas.convert("RGBA"), overlay)
    canvas.paste(merged.convert("RGB"))


def render_story_card(
    item: dict,
    idx: int,
    total: int,
    slot_name: str,
    dt: datetime,
    img_path: str,
    out_jpg: str,
):
    style = BROADCAST_STYLES[idx % len(BROADCAST_STYLES)]
    canvas = Image.new("RGB", (WIDTH, HEIGHT), style["bg"])

    with Image.open(img_path) as raw_im:
        im = raw_im.convert("RGB")
        if style["mode"] == "split_studio":
            # Top 58% crisp full-bleed photo + deep studio lower-third panel
            photo_h = 740
            cover = _fit_cover_image(im, WIDTH, photo_h)
            canvas.paste(cover, (0, 0))
            _apply_bottom_gradient(canvas, 520, photo_h, style["panel"])
            draw = ImageDraw.Draw(canvas)
            draw.rectangle([0, photo_h, WIDTH, HEIGHT], fill=style["panel"])
            draw.rectangle([0, photo_h - 6, WIDTH, photo_h + 4], fill=style["accent"])
        else:
            # Full-bleed vertical poster with cinematic gradient overlay
            cover = _fit_cover_image(im, WIDTH, HEIGHT)
            cover = ImageEnhance.Contrast(cover).enhance(1.08)
            canvas.paste(cover, (0, 0))
            _apply_bottom_gradient(canvas, 460, HEIGHT, style["bg"])
            draw = ImageDraw.Draw(canvas)

    # Top broadcast header bar: LIVE pill + BREAKING NEWS / TOP N counter
    f_live = load_font(20, bold=True)
    f_badge = load_font(22, bold=True)
    f_meta = load_font(19, bold=True)

    # Dark translucent top pill backing for legibility over any photo
    draw.rounded_rectangle([24, 24, WIDTH - 24, 82], radius=14, fill=(12, 14, 22))
    # Red LIVE indicator
    draw.rounded_rectangle([34, 34, 118, 72], radius=10, fill=(225, 29, 46))
    draw.ellipse([44, 47, 56, 59], fill=(255, 255, 255))
    draw.text((62, 41), "LIVE", font=f_live, fill=(255, 255, 255))

    # Yellow/Accent BREAKING NEWS badge
    badge_txt = "BREAKING NEWS" if idx == 0 else f"TOP {total} • #{idx + 1}"
    draw.rounded_rectangle([128, 34, 342, 72], radius=10, fill=style["accent"])
    draw.text((142, 40), badge_txt, font=f_live, fill=style["accent_fg"])

    # Right-aligned brand + slot
    brand_txt = f"BTV {slot_name}"
    draw.text((WIDTH - 195, 41), brand_txt, font=f_meta, fill=(240, 244, 250))

    # Timestamp & category chip above lower-third headline
    y_cursor = 768 if style["mode"] == "split_studio" else 730
    cat_label = item["category"][:22]
    chip_w = min(WIDTH - 64, 13 * len(cat_label) + 34)
    draw.rounded_rectangle([32, y_cursor, 32 + chip_w, y_cursor + 38], radius=8, fill=style["badge_bg"])
    draw.text((46, y_cursor + 7), cat_label, font=load_font(20, bold=True), fill=style["badge_fg"])

    time_txt = dt.strftime("%d %b %Y • %I:%M %p IST")
    draw.text((32 + chip_w + 16, y_cursor + 8), time_txt, font=load_font(19, bold=False), fill=(225, 230, 240))

    # Main high-impact headline
    y_cursor += 54
    headline = item["viral_title"] if idx == 0 else item["title"]
    font_size = 42 if idx == 0 else 38
    f_head = load_font(font_size, bold=True)
    lines = wrap_text_all_words(draw, headline, f_head, WIDTH - 64)
    while len(lines) > 4 and font_size > 26:
        font_size -= 2
        f_head = load_font(font_size, bold=True)
        lines = wrap_text_all_words(draw, headline, f_head, WIDTH - 64)

    for line in lines[:4]:
        # Subtle drop shadow for crisp readability
        draw.text((34, y_cursor + 2), line, font=f_head, fill=(0, 0, 0))
        draw.text((32, y_cursor), line, font=f_head, fill=(255, 255, 255))
        y_cursor += font_size + 10

    # Summary lines
    y_cursor += 10
    f_sub = load_font(24, bold=False)
    sub_lines = wrap_text_all_words(draw, item["summary"], f_sub, WIDTH - 64)
    for sline in sub_lines[:3]:
        if y_cursor + 32 > HEIGHT - 74:
            break
        draw.text((32, y_cursor), sline, font=f_sub, fill=(220, 226, 238))
        y_cursor += 31

    # Bottom broadcast footer bar
    draw.rectangle([0, HEIGHT - 56, WIDTH, HEIGHT], fill=(10, 12, 18))
    draw.rectangle([32, HEIGHT - 46, 228, HEIGHT - 12], fill=style["accent"])
    draw.text((46, HEIGHT - 40), "BRAHMINS TV", font=load_font(20, bold=True), fill=style["accent_fg"])
    draw.text(
        (244, HEIGHT - 39),
        f"FLASH UPDATE {idx + 1} OF {total} • BRAHMINSTV.COM",
        font=load_font(18, bold=True),
        fill=(235, 240, 248),
    )

    canvas.save(out_jpg, "JPEG", quality=88, optimize=True)


async def synth_tts(text: str, voice: str, out_mp3: str) -> bool:
    try:
        import edge_tts

        comm = edge_tts.Communicate(text=text, voice=voice)
        await comm.save(out_mp3)
        return os.path.exists(out_mp3) and os.path.getsize(out_mp3) > 500
    except Exception:
        return False


def probe_duration(media_path: str) -> float:
    try:
        cmd = [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            media_path,
        ]
        out = subprocess.check_output(cmd, stderr=subprocess.STDOUT, text=True).strip()
        val = float(out)
        return val if val > 0.5 else 6.0
    except Exception:
        return 6.0


def build_clip_mp4(jpg_path: str, mp3_path: str | None, out_mp4: str, idx: int) -> float:
    zoom_speed = 0.0009 if idx == 0 else 0.0005
    if mp3_path and os.path.exists(mp3_path):
        dur = probe_duration(mp3_path) + 0.35
        frames = max(24, int(math.ceil(dur * FPS)))
        vf = (
            f"zoompan=z='min(zoom+{zoom_speed},1.14)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
            f":d={frames}:s={WIDTH}x{HEIGHT}:fps={FPS},format=yuv420p"
        )
        cmd = [
            "ffmpeg",
            "-y",
            "-loop",
            "1",
            "-i",
            jpg_path,
            "-i",
            mp3_path,
            "-vf",
            vf,
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            VIDEO_CRF,
            "-maxrate",
            VIDEO_MAXRATE,
            "-bufsize",
            VIDEO_BUFSIZE,
            "-c:a",
            "aac",
            "-b:a",
            AUDIO_BITRATE,
            "-ac",
            "1",
            "-t",
            f"{dur:.2f}",
            "-movflags",
            "+faststart",
            out_mp4,
        ]
    else:
        dur = 6.5 if idx == 0 else 5.0
        frames = int(dur * FPS)
        vf = (
            f"zoompan=z='min(zoom+{zoom_speed},1.14)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
            f":d={frames}:s={WIDTH}x{HEIGHT}:fps={FPS},format=yuv420p"
        )
        cmd = [
            "ffmpeg",
            "-y",
            "-loop",
            "1",
            "-i",
            jpg_path,
            "-f",
            "lavfi",
            "-i",
            "anullsrc=channel_layout=mono:sample_rate=24000",
            "-vf",
            vf,
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            VIDEO_CRF,
            "-maxrate",
            VIDEO_MAXRATE,
            "-bufsize",
            VIDEO_BUFSIZE,
            "-c:a",
            "aac",
            "-b:a",
            AUDIO_BITRATE,
            "-ac",
            "1",
            "-t",
            f"{dur:.2f}",
            "-movflags",
            "+faststart",
            out_mp4,
        ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return dur


def concat_clips(clip_paths: list[str], out_mp4: str, work_dir: str):
    list_txt = os.path.join(work_dir, "clips.txt")
    with open(list_txt, "w", encoding="utf-8") as f:
        for p in clip_paths:
            safe_p = p.replace("\\", "/").replace("'", "'\\''")
            f.write(f"file '{safe_p}'\n")
    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        list_txt,
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        VIDEO_CRF,
        "-maxrate",
        VIDEO_MAXRATE,
        "-bufsize",
        VIDEO_BUFSIZE,
        "-c:a",
        "aac",
        "-b:a",
        AUDIO_BITRATE,
        "-ac",
        "1",
        "-movflags",
        "+faststart",
        out_mp4,
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    dt = now_ist()
    slot = slot_label_ist(dt)
    pool = fetch_published_pool(dt)
    if not pool:
        print("[SKIP] No news items available from feeds or files; skipping dummy video generation.")
        sys.exit(0)

    used_data = load_json_safe(USED_HEADLINES_FILE, {"used_ids": [], "used_titles": []})
    used_ids = set(used_data.get("used_ids") or [])
    used_titles = {t.lower().strip() for t in (used_data.get("used_titles") or [])}

    fresh_pool = [
        it
        for it in pool
        if it["story_id"] not in used_ids and it["title"].lower().strip() not in used_titles
    ]
    if len(fresh_pool) < 5:
        fresh_pool = pool

    scored = []
    for it in fresh_pool:
        sc = score_story(it)
        it_copy = dict(it)
        it_copy["viral_score"] = sc
        scored.append(it_copy)
    scored.sort(key=lambda x: x["viral_score"], reverse=True)

    work_dir = tempfile.mkdtemp(prefix="btv_build_")
    rendered_items = []
    clip_paths = []
    total_dur = 0.0

    try:
        # Finalize up to TARGET_MAX_ITEMS (25) stories that each have a valid downloaded image
        finalized = []
        for cand in scored:
            if len(finalized) >= TARGET_MAX_ITEMS:
                break
            if is_duplicate_story(cand, finalized):
                continue
            candidates = cand.get("image_candidates") or []
            if not candidates:
                continue
            img_local = os.path.join(work_dir, f"img_{len(finalized)}.bin")
            resolved_url = download_best_image(candidates, img_local)
            if not resolved_url:
                continue
            c_copy = dict(cand)
            c_copy["local_image_path"] = img_local
            c_copy["resolved_image_url"] = resolved_url
            finalized.append(c_copy)

        if not finalized:
            print("[SKIP] Zero stories with valid images could be downloaded; skipping dummy video generation.")
            sys.exit(0)

        final_count = len(finalized)
        stamp = dt.strftime("%d %b %Y • %I:%M %p IST")
        dynamic_bulletin_title = f"BRAHMINS TV • TOP {final_count} VIRAL NEWS ({slot} • {stamp})"

        for i, item in enumerate(finalized):
            is_hook = i == 0
            item["is_hook"] = is_hook
            item["viral_title"] = make_viral_title(item, is_hook, slot, dt)
            item["narration"] = build_narration_script(item, is_hook, slot, final_count)

            jpg_path = os.path.join(work_dir, f"card_{i}.jpg")
            render_story_card(
                item,
                i,
                final_count,
                slot,
                dt,
                item["local_image_path"],
                jpg_path,
            )
            mp3_path = os.path.join(work_dir, f"tts_{i}.mp3")
            voice = VOICES[i % len(VOICES)]
            tts_ok = asyncio.run(synth_tts(item["narration"], voice, mp3_path))
            clip_mp4 = os.path.join(work_dir, f"clip_{i}.mp4")
            dur = build_clip_mp4(jpg_path, mp3_path if tts_ok else None, clip_mp4, i)
            clip_paths.append(clip_mp4)
            total_dur += dur
            rendered_items.append({
                "rank": i + 1,
                "story_id": item["story_id"],
                "is_hook": is_hook,
                "viral_score": item["viral_score"],
                "category": item["category"],
                "title": item["title"],
                "viral_title": item["viral_title"],
                "summary": item["summary"],
                "narration": item["narration"],
                "image_url": item["resolved_image_url"],
                "published_at": item["published_at"],
                "event_at": item["event_at"],
                "event_age_hours": item["event_age_hours"],
                "duration_seconds": round(dur, 2),
            })

        concat_clips(clip_paths, OUTPUT_MP4, work_dir)
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)

    manifest = {
        "bulletin_id": f"BTV-TOP{len(rendered_items)}-{slot}-{dt.strftime('%Y%m%d-%H%M')}",
        "bulletin_title": dynamic_bulletin_title,
        "top_count": len(rendered_items),
        "slot": slot,
        "generated_at": dt.isoformat(),
        "window_hours": BULLETIN_WINDOW_HOURS,
        "output_video": OUTPUT_MP4,
        "file_size_bytes": os.path.getsize(OUTPUT_MP4) if os.path.exists(OUTPUT_MP4) else 0,
        "total_rendered": len(rendered_items),
        "total_duration_seconds": round(total_dur, 2),
        "lead_story": rendered_items[0]["viral_title"],
        "items": rendered_items,
    }
    save_json_safe(MANIFEST_FILE, manifest)
    print(f"[OK] Built {dynamic_bulletin_title} -> {OUTPUT_MP4} ({len(rendered_items)} cards, {total_dur:.1f}s)")


if __name__ == "__main__":
    main()
