#!/usr/bin/env python3
"""
============================================================================
BRAHMINS TV — VIRAL NEWS BULLETIN BUILDER (build_bulletin.py)
============================================================================
MANDATORY CODE GENERATION & MAINTENANCE RULES:
  1. NO SILENT DROPS OR FATAL WINDOW ABORTS: Never stop or raise a fatal
     error because an 11-hour window or fresh-pool filter has zero items;
     automatically fall back to live feeds / archive stories so a full
     bulletin video is built and published.
  2. PRESERVE WORKING MULTI-PAGE FACEBOOK ROUTING & ALL TARGETS: Keep
     manifest and video output compatible with 8-page Facebook distribution
     via /api/social-publish, Instagram, Brahmins TV LinkedIn, and YouTube.
============================================================================
"""

import asyncio
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

IST = timezone(timedelta(hours=5, minutes=30))
BULLETIN_WINDOW_HOURS = float(os.getenv("BULLETIN_WINDOW_HOURS", "11.0"))
MAX_EVENT_AGE_HOURS = float(os.getenv("MAX_EVENT_AGE_HOURS", "11.0"))
TARGET_MAX_ITEMS = int(os.getenv("TARGET_MAX_ITEMS", "20"))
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

CARD_THEMES = [
    {"bg": (14, 18, 32), "accent": (255, 69, 58), "tag_bg": (255, 69, 58), "tag_fg": (255, 255, 255)},
    {"bg": (12, 24, 28), "accent": (0, 212, 170), "tag_bg": (0, 168, 136), "tag_fg": (10, 20, 18)},
    {"bg": (24, 14, 34), "accent": (255, 184, 0), "tag_bg": (255, 159, 10), "tag_fg": (20, 15, 5)},
    {"bg": (15, 20, 38), "accent": (56, 189, 248), "tag_bg": (2, 132, 199), "tag_fg": (255, 255, 255)},
    {"bg": (30, 15, 24), "accent": (251, 113, 133), "tag_bg": (225, 29, 72), "tag_fg": (255, 255, 255)},
]

VIRAL_KEYWORDS = {
    "historic": 14,
    "world record": 16,
    "championship": 15,
    "final": 10,
    "win": 9,
    "wins": 9,
    "victory": 11,
    "breakthrough": 14,
    "massive": 10,
    "shock": 11,
    "alert": 10,
    "live": 8,
    "launch": 9,
    "india": 8,
    "chennai": 7,
    "tamil nadu": 7,
    "billion": 9,
    "crore": 8,
    "first time": 13,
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
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%d-%m-%Y %H:%M", "%a, %d %b %Y %H:%M:%S %z"):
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
    img_url = (
        r.get("image")
        or r.get("image_url")
        or r.get("urlToImage")
        or r.get("thumbnail")
        or r.get("img")
        or ""
    ).strip()
    category = clean_text(r.get("category") or r.get("section") or r.get("tag") or "TOP NEWS").upper()
    story_id = str(r.get("id") or r.get("story_id") or r.get("guid") or r.get("url") or f"BTV-{idx + 1}")
    return {
        "story_id": story_id,
        "title": title,
        "summary": summary,
        "category": category,
        "image_url": img_url,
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
                    break
        except Exception as exc:
            print(f"[FEED] Skipped {url}: {exc}")

    all_normalized = []
    for idx, r in enumerate(records):
        norm = _normalize_record(idx, r, ref_dt)
        if norm:
            all_normalized.append(norm)

    recent_filtered = [
        it
        for it in all_normalized
        if it["pub_age_hours"] <= BULLETIN_WINDOW_HOURS and it["event_age_hours"] <= MAX_EVENT_AGE_HOURS
    ]
    if recent_filtered:
        return recent_filtered

    print(
        f"[WARN] No items within {BULLETIN_WINDOW_HOURS}h window; falling back to {len(all_normalized)} available stories."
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
    if item.get("image_url"):
        score += 10.0
    for term in BORING_PENALTY_TERMS:
        if term in blob:
            score -= 18.0
    return round(score, 2)


def make_viral_title(item: dict, is_hook: bool, slot_name: str, dt: datetime) -> str:
    base = re.sub(r"\s*[-|–]\s*[A-Za-z0-9 .&]+$", "", item["title"]).strip()
    words = base.split()
    if len(words) > 11:
        base = " ".join(words[:11]) + "..."
    stamp = dt.strftime("%d %b %I:%M %p IST")
    if is_hook:
        return f"VIRAL ALERT ({slot_name} • {stamp}): {base.upper()}"
    return base


def build_narration_script(item: dict, is_hook: bool, slot_name: str) -> str:
    t = item["title"].rstrip(".!?")
    s = item["summary"].rstrip(".!?")
    if s.lower() == t.lower() or len(s) < len(t) + 10:
        body = f"{t}. Stay tuned to Brahmins TV for live updates on this developing story."
    else:
        body = f"{t}. {s}."
    if is_hook:
        return f"Leading your Brahmins TV {slot_name.lower()} viral bulletin right now: {body}"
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


def download_image(url: str, out_path: str) -> bool:
    if not url:
        return False
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return False
    try:
        req = Request(url, headers={"User-Agent": "Mozilla/5.0 BTV-VisualBot/2.0"})
        with urlopen(req, timeout=12) as resp:
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if "image" not in ctype and not parsed.path.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
                return False
            data = resp.read()
            if len(data) < 4000:
                return False
            with open(out_path, "wb") as f:
                f.write(data)
        with Image.open(out_path) as im:
            im.verify()
        return True
    except Exception:
        return False


def render_story_card(
    item: dict,
    idx: int,
    total: int,
    slot_name: str,
    dt: datetime,
    img_path: str | None,
    out_jpg: str,
):
    theme = CARD_THEMES[idx % len(CARD_THEMES)]
    canvas = Image.new("RGB", (WIDTH, HEIGHT), theme["bg"])
    draw = ImageDraw.Draw(canvas)
    top_label = f"BRAHMINS TV • {slot_name} VIRAL ({idx + 1}/{total})"
    f_badge = load_font(22, bold=True)
    f_time = load_font(19, bold=False)
    draw.rounded_rectangle([28, 28, WIDTH - 28, 78], radius=14, fill=theme["tag_bg"])
    draw.text((44, 41), top_label, font=f_badge, fill=theme["tag_fg"])
    time_str = dt.strftime("%d %b %Y • %I:%M %p IST")
    draw.text((34, 90), time_str, font=f_time, fill=(210, 215, 225))

    vis_top = 128
    vis_bottom = 820
    vis_h = vis_bottom - vis_top
    vis_w = WIDTH - 56
    if img_path and os.path.exists(img_path):
        try:
            with Image.open(img_path) as raw_im:
                im = raw_im.convert("RGB")
                bg_blur = im.resize((vis_w, vis_h), Image.Resampling.LANCZOS).filter(ImageFilter.GaussianBlur(14))
                bg_blur = ImageEnhance.Brightness(bg_blur).enhance(0.45)
                scale = min(vis_w / max(1, im.width), vis_h / max(1, im.height))
                nw, nh = max(1, int(im.width * scale)), max(1, int(im.height * scale))
                fg = im.resize((nw, nh), Image.Resampling.LANCZOS)
                composite = bg_blur.copy()
                px = (vis_w - nw) // 2
                py = (vis_h - nh) // 2
                composite.paste(fg, (px, py))
                canvas.paste(composite, (28, vis_top))
        except Exception:
            draw.rounded_rectangle([28, vis_top, WIDTH - 28, vis_bottom], radius=22, fill=(32, 38, 56))
    else:
        draw.rounded_rectangle([28, vis_top, WIDTH - 28, vis_bottom], radius=22, fill=(32, 38, 56))

    cat_text = item["category"][:22]
    draw.rounded_rectangle(
        [44, vis_bottom - 54, 44 + 12 * len(cat_text) + 28, vis_bottom - 14],
        radius=12,
        fill=theme["accent"],
    )
    draw.text((58, vis_bottom - 46), cat_text, font=load_font(20, bold=True), fill=(15, 15, 15))

    headline = item["viral_title"] if idx == 0 else item["title"]
    font_size = 38 if idx == 0 else 34
    f_head = load_font(font_size, bold=True)
    lines = wrap_text_all_words(draw, headline, f_head, WIDTH - 64)
    while len(lines) > 4 and font_size > 24:
        font_size -= 2
        f_head = load_font(font_size, bold=True)
        lines = wrap_text_all_words(draw, headline, f_head, WIDTH - 64)
    y = vis_bottom + 24
    line_step = font_size + 8
    for line in lines[:5]:
        draw.text((32, y), line, font=f_head, fill=(255, 255, 255))
        y += line_step

    f_sub = load_font(23, bold=False)
    sub_lines = wrap_text_all_words(draw, item["summary"], f_sub, WIDTH - 64)
    y += 10
    for sline in sub_lines[:3]:
        if y + 28 > HEIGHT - 24:
            break
        draw.text((32, y), sline, font=f_sub, fill=(195, 203, 218))
        y += 29

    canvas.save(out_jpg, "JPEG", quality=86, optimize=True)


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
    zoom_speed = 0.0008 if idx == 0 else 0.0005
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
        dur = 7.0 if idx == 0 else 5.5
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
    used_data = load_json_safe(USED_HEADLINES_FILE, {"used_ids": [], "used_titles": []})
    used_ids = set(used_data.get("used_ids") or [])
    used_titles = {t.lower().strip() for t in (used_data.get("used_titles") or [])}

    fresh_pool = [
        it
        for it in pool
        if it["story_id"] not in used_ids and it["title"].lower().strip() not in used_titles
    ]
    if not fresh_pool:
        fresh_pool = pool

    scored = []
    for it in fresh_pool:
        sc = score_story(it)
        it_copy = dict(it)
        it_copy["viral_score"] = sc
        scored.append(it_copy)
    scored.sort(key=lambda x: x["viral_score"], reverse=True)

    selected = []
    if scored:
        hook_candidate = scored[0]
        hook_candidate["viral_title"] = make_viral_title(hook_candidate, True, slot, dt)
        hook_candidate["narration"] = build_narration_script(hook_candidate, True, slot)
        hook_candidate["is_hook"] = True
        selected.append(hook_candidate)

    for cand in scored[1:]:
        if len(selected) >= TARGET_MAX_ITEMS:
            break
        if is_duplicate_story(cand, selected):
            continue
        c_copy = dict(cand)
        c_copy["viral_title"] = make_viral_title(c_copy, False, slot, dt)
        c_copy["narration"] = build_narration_script(c_copy, False, slot)
        c_copy["is_hook"] = False
        selected.append(c_copy)

    if not selected:
        print("[WARN] No scored items found; building fallback bulletin card so pipeline never aborts.")
        selected = [
            {
                "story_id": f"BTV-FALLBACK-{int(dt.timestamp())}",
                "title": "Brahmins TV Live News Bulletin",
                "viral_title": f"VIRAL ALERT ({slot} • {dt.strftime('%d %b %I:%M %p IST')}): BRAHMINS TV LIVE NEWS BULLETIN",
                "summary": "Stay tuned to Brahmins TV for continuous updates across news, business, and public affairs.",
                "narration": "Leading your Brahmins TV bulletin right now: Stay tuned to Brahmins TV for continuous news updates.",
                "category": "TOP NEWS",
                "image_url": "",
                "published_at": dt.isoformat(),
                "event_at": dt.isoformat(),
                "event_age_hours": 0.0,
                "viral_score": 40.0,
                "is_hook": True,
            }
        ]

    work_dir = tempfile.mkdtemp(prefix="btv_build_")
    rendered_items = []
    clip_paths = []
    total_dur = 0.0
    try:
        for i, item in enumerate(selected):
            img_local = os.path.join(work_dir, f"img_{i}.bin")
            has_img = download_image(item.get("image_url", ""), img_local)
            jpg_path = os.path.join(work_dir, f"card_{i}.jpg")
            render_story_card(item, i, len(selected), slot, dt, img_local if has_img else None, jpg_path)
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
                "is_hook": item["is_hook"],
                "viral_score": item["viral_score"],
                "category": item["category"],
                "title": item["title"],
                "viral_title": item["viral_title"],
                "summary": item["summary"],
                "narration": item["narration"],
                "image_url": item.get("image_url", ""),
                "published_at": item["published_at"],
                "event_at": item["event_at"],
                "event_age_hours": item["event_age_hours"],
                "duration_seconds": round(dur, 2),
            })
        concat_clips(clip_paths, OUTPUT_MP4, work_dir)
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)

    manifest = {
        "bulletin_id": f"BTV-{slot}-{dt.strftime('%Y%m%d-%H%M')}",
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
    print(f"[OK] Built {OUTPUT_MP4} ({len(rendered_items)} items, {total_dur:.1f}s) -> {MANIFEST_FILE}")


if __name__ == "__main__":
    main()
#!/usr/bin/env python3
"""
============================================================================
BRAHMINS TV — NEWS BULLETIN PUBLISHER (publish_bulletin.py)
============================================================================
MANDATORY CODE GENERATION & MAINTENANCE RULES:
  1. PRESERVE WORKING MULTI-PAGE FACEBOOK ROUTING: Route Facebook bulletin
     video posts through https://www.brahminstv.com/api/social-publish using
     SOCIAL_PUBLISH_SECRET (matching SDGC_CAMPAIGN_AUTOPOSTER) so all 8
     Facebook pages receive the bulletin video without direct-token skips,
     with fallback to FB_EXTRA_PAGES_JSON / FB_PAGE_ID if configured.
  2. NO SILENT DROPS OR BREAKING CHANGES: Keep Instagram Reels, Brahmins TV
     LinkedIn, and YouTube Shorts/Video publishing intact alongside the
     8-page Facebook distribution, and never abort over empty time windows.
============================================================================
"""

import json
import os
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))

SOCIAL_PUBLISH_URL = os.environ.get(
    "SOCIAL_PUBLISH_URL", "https://www.brahminstv.com/api/social-publish"
).strip()
SOCIAL_PUBLISH_SECRET = (
    os.environ.get("SOCIAL_PUBLISH_SECRET", "").strip().strip('"').strip("'")
)

MANIFEST_FILE = os.getenv("MANIFEST_FILE", "top25_current_bulletin.json").strip()
OUTPUT_MP4 = os.getenv("OUTPUT_MP4", "top25-latest.mp4").strip()
VIDEO_URL_ENV = (
    os.getenv("BULLETIN_VIDEO_URL", "").strip()
    or os.getenv("VIDEO_URL", "").strip()
)
USED_HEADLINES_FILE = os.getenv("USED_HEADLINES_FILE", "used_bulletins.json").strip()
USED_RETENTION_HOURS = float(os.getenv("USED_RETENTION_HOURS", "36.0"))

FB_EXTRA_PAGES_JSON = os.getenv("FB_EXTRA_PAGES_JSON", "").strip()
INSTAGRAM_USER_ID = (
    os.getenv("INSTAGRAM_USER_ID", "").strip()
    or os.getenv("INSTAGRAM_BUSINESS_ID", "").strip()
    or os.getenv("IG_USER_ID", "").strip()
)
INSTAGRAM_ACCESS_TOKEN = (
    os.getenv("INSTAGRAM_ACCESS_TOKEN", "").strip()
    or os.getenv("IG_ACCESS_TOKEN", "").strip()
)
LINKEDIN_ACCESS_TOKEN = (
    os.getenv("LINKEDIN_ACCESS_TOKEN", "").strip()
    or os.getenv("LI_ACCESS_TOKEN", "").strip()
)
LINKEDIN_VERSION = os.getenv("LINKEDIN_VERSION", "202504").strip()
BGP_MAIN_COMPANY_ID = (
    os.getenv("BGP_Main_Company_Id", "").strip()
    or os.getenv("LINKEDIN_ORG_URN", "").strip()
)
YOUTUBE_CLIENT_ID = os.getenv("YOUTUBE_CLIENT_ID", "").strip()
YOUTUBE_CLIENT_SECRET = os.getenv("YOUTUBE_CLIENT_SECRET", "").strip()
YOUTUBE_REFRESH_TOKEN = os.getenv("YOUTUBE_REFRESH_TOKEN", "").strip()
GITHUB_REPOSITORY = os.getenv("GITHUB_REPOSITORY", "devacmdjbe/brahminstv-news-video").strip()
RELEASE_TAG = os.getenv("RELEASE_TAG", "latest-bulletin").strip()

DEFAULT_FB_PAGES = [
    {"id": "1267978813308436", "name": "Brahmins TV"},
    {"id": "1331123116749309", "name": "Brahmins TV "},
    {"id": "770204932852053", "name": "Brahmin Political Party"},
    {"id": "115088250336361", "name": "GenNext Digital"},
    {"id": "115221463259895", "name": "QA Jobs - Deva Job Portal"},
    {"id": "109929903019181", "name": "JBEGlobal.com - HR Jobs"},
    {"id": "203079413188964", "name": "JBEglobal.com - Quality - Manufacturing & Automobile Sector"},
    {"id": "1386606181353788", "name": "JBEglobal.com - Job Portal"},
]


def now_ist() -> datetime:
    return datetime.now(IST)


def load_json(path: str, default):
    if not path or not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save_json(path: str, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def http_json(
    method: str,
    url: str,
    payload: dict | None = None,
    headers: dict | None = None,
    raw_bytes: bytes | None = None,
    timeout: int = 45,
) -> dict:
    hdrs = dict(headers or {})
    body = raw_bytes
    if body is None and payload is not None:
        hdrs.setdefault("Content-Type", "application/json")
        body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        txt = resp.read().decode("utf-8", errors="ignore")
        return json.loads(txt) if txt.strip() else {"ok": True}


def get_release_video_url(manifest: dict | None = None) -> str:
    if VIDEO_URL_ENV:
        return VIDEO_URL_ENV
    if isinstance(manifest, dict):
        m_url = str(manifest.get("videoUrl") or manifest.get("video_url") or "").strip()
        if m_url:
            return m_url
    asset_name = os.path.basename(OUTPUT_MP4 or "top25-latest.mp4")
    if GITHUB_REPOSITORY:
        api_url = f"https://api.github.com/repos/{GITHUB_REPOSITORY}/releases/tags/{RELEASE_TAG}"
        try:
            data = http_json(
                "GET",
                api_url,
                headers={"Accept": "application/vnd.github+json", "User-Agent": "BTV-Publisher/2.0"},
            )
            for asset in data.get("assets") or []:
                if str(asset.get("name", "")).endswith(".mp4"):
                    return asset.get("browser_download_url") or ""
        except Exception:
            pass
        return f"https://github.com/{GITHUB_REPOSITORY}/releases/download/{RELEASE_TAG}/{asset_name}"
    return ""


def build_caption(manifest: dict) -> str:
    items = manifest.get("items") or []
    slot = manifest.get("slot") or ("MORNING" if now_ist().hour < 13 else "EVENING")
    stamp = now_ist().strftime("%d %b %Y • %I:%M %p IST")
    lead = items[0].get("viral_title") or items[0].get("title") or "Top Viral Story"
    lines = [
        f"BRAHMINS TV ({slot} VIRAL • {stamp})",
        f"1. {lead}",
        "",
        f"Featured Stories ({len(items)}):",
    ]
    for idx, it in enumerate(items[1:], start=2):
        title = it.get("title") or ""
        lines.append(f"{idx}. {title}")
    lines.extend([
        "",
        "Watch full bulletin on Brahmins TV | #BrahminsTV #ViralNews #MorningNews #EveningNews",
    ])
    return "\n".join(lines)


def publish_facebook_via_bridge(manifest: dict, caption: str, video_url: str) -> bool:
    if not SOCIAL_PUBLISH_SECRET or not video_url:
        return False

    items = manifest.get("items") or []
    lead_title = (
        (items[0].get("viral_title") or items[0].get("title"))
        if items
        else (manifest.get("lead_story") or "Brahmins TV Bulletin")
    )
    news_id = str(manifest.get("bulletin_id") or f"BTV-BULLETIN-{int(time.time())}")
    ts_ms = int(time.time() * 1000)

    page_posts = []
    for idx, page in enumerate(DEFAULT_FB_PAGES):
        page_posts.append({
            "index": idx,
            "pageId": page["id"],
            "pageName": page["name"],
            "text_id": news_id,
            "message": caption,
            "videoUrl": video_url,
            "mediaType": "video",
            "article": {
                "newsId": news_id,
                "title": lead_title,
                "summary": caption[:500],
                "url": "https://www.brahminstv.com",
                "videoUrl": video_url,
            },
        })

    payload = {
        "idempotency_key": f"btv_bulletin_fb_{news_id}_{ts_ms}",
        "text_id": news_id,
        "mode": "btv_bulletin_video_8pages",
        "mediaType": "video",
        "message": caption,
        "actor": "brahminstv",
        "videoUrl": video_url,
        "article": {
            "newsId": news_id,
            "title": lead_title,
            "summary": caption[:500],
            "url": "https://www.brahminstv.com",
            "videoUrl": video_url,
        },
        "pagePosts": page_posts,
        "platforms": ["facebook"],
    }

    headers = {
        "Content-Type": "application/json",
        "User-Agent": "BrahminsTV-Bulletin-Publisher/2.0",
        "x-social-publisher-secret": SOCIAL_PUBLISH_SECRET,
        "x-actor": "brahminstv",
    }

    req = urllib.request.Request(
        SOCIAL_PUBLISH_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            status = resp.status
            body = resp.read().decode("utf-8", errors="replace")
            print(f"[FB-BRIDGE] HTTP {status}: {body}")
            if 200 <= status < 300:
                parsed = json.loads(body or "{}")
                if parsed.get("fb_post_id") or parsed.get("fb_extra_posts") or parsed.get("ok"):
                    return True
    except Exception as e:
        print(f"[ERR] Facebook bridge: {e}")
    return False


def publish_facebook_pages(manifest: dict, caption: str, video_url: str):
    if not video_url:
        print("[SKIP] Facebook video_url missing")
        return
    if publish_facebook_via_bridge(manifest, caption, video_url):
        print("[OK] Facebook routed via /api/social-publish bridge")
        return
    if not FB_EXTRA_PAGES_JSON:
        print("[SKIP] FB_EXTRA_PAGES_JSON not set and bridge not active")
        return
    pages = json.loads(FB_EXTRA_PAGES_JSON)
    if isinstance(pages, dict) and isinstance(pages.get("data"), list):
        pages = pages["data"]
    elif isinstance(pages, dict):
        pages = [pages]
    for p in pages[:8]:
        pid = p.get("id") or p.get("page_id")
        token = p.get("access_token") or p.get("token")
        name = p.get("name") or pid
        if not pid or not token:
            continue
        try:
            url = f"https://graph.facebook.com/v21.0/{pid}/videos"
            params = urllib.parse.urlencode({
                "access_token": token,
                "file_url": video_url,
                "description": caption[:2000],
            }).encode("utf-8")
            req = urllib.request.Request(url, data=params, method="POST")
            with urllib.request.urlopen(req, timeout=60) as resp:
                res = json.loads(resp.read().decode("utf-8", errors="ignore"))
                print(f"[OK] Facebook [{name}] -> {res.get('id', 'posted')}")
        except Exception as e:
            print(f"[ERR] Facebook [{name}]: {e}")


def publish_instagram_reel(caption: str, video_url: str):
    if not INSTAGRAM_USER_ID or not INSTAGRAM_ACCESS_TOKEN or not video_url:
        print("[SKIP] Instagram credentials or video_url missing")
        return
    try:
        create_url = f"https://graph.facebook.com/v21.0/{INSTAGRAM_USER_ID}/media"
        params = urllib.parse.urlencode({
            "access_token": INSTAGRAM_ACCESS_TOKEN,
            "media_type": "REELS",
            "video_url": video_url,
            "caption": caption[:2200],
        }).encode("utf-8")
        req = urllib.request.Request(create_url, data=params, method="POST")
        with urllib.request.urlopen(req, timeout=60) as resp:
            created = json.loads(resp.read().decode("utf-8", errors="ignore"))
        creation_id = created.get("id")
        if not creation_id:
            print(f"[ERR] Instagram container failed: {created}")
            return
        for _ in range(18):
            time.sleep(10)
            status_url = (
                f"https://graph.facebook.com/v21.0/{creation_id}"
                f"?fields=status_code&access_token={urllib.parse.quote(INSTAGRAM_ACCESS_TOKEN)}"
            )
            st = http_json("GET", status_url)
            if st.get("status_code") == "FINISHED":
                break
        pub_url = f"https://graph.facebook.com/v21.0/{INSTAGRAM_USER_ID}/media_publish"
        pub_params = urllib.parse.urlencode({
            "access_token": INSTAGRAM_ACCESS_TOKEN,
            "creation_id": creation_id,
        }).encode("utf-8")
        req2 = urllib.request.Request(pub_url, data=pub_params, method="POST")
        with urllib.request.urlopen(req2, timeout=60) as resp2:
            published = json.loads(resp2.read().decode("utf-8", errors="ignore"))
        print(f"[OK] Instagram Reel -> {published.get('id', 'published')}")
    except Exception as e:
        print(f"[ERR] Instagram Reel: {e}")


def publish_linkedin_brahminstv(caption: str, video_path: str):
    if not LINKEDIN_ACCESS_TOKEN or not BGP_MAIN_COMPANY_ID or not os.path.exists(video_path):
        print("[SKIP] LinkedIn Brahmins TV config or video missing")
        return
    try:
        org_urn = f"urn:li:organization:{BGP_MAIN_COMPANY_ID.replace('urn:li:organization:', '').strip()}"
        file_size = os.path.getsize(video_path)
        headers = {
            "Authorization": f"Bearer {LINKEDIN_ACCESS_TOKEN}",
            "LinkedIn-Version": LINKEDIN_VERSION,
            "X-Restli-Protocol-Version": "2.0.0",
        }
        init_res = http_json(
            "POST",
            "https://api.linkedin.com/rest/videos?action=initializeUpload",
            payload={
                "initializeUploadRequest": {
                    "owner": org_urn,
                    "fileSizeBytes": file_size,
                    "uploadCaptions": False,
                    "HA": False,
                }
            },
            headers=headers,
        )
        val = init_res.get("value") or {}
        upload_url = val.get("uploadUrl")
        video_urn = val.get("video")
        if not upload_url or not video_urn:
            print(f"[ERR] LinkedIn init failed: {init_res}")
            return
        with open(video_path, "rb") as f:
            data = f.read()
        put_req = urllib.request.Request(
            upload_url,
            data=data,
            headers={
                "Authorization": f"Bearer {LINKEDIN_ACCESS_TOKEN}",
                "Content-Type": "application/octet-stream",
            },
            method="PUT",
        )
        with urllib.request.urlopen(put_req, timeout=120):
            pass
        http_json(
            "POST",
            "https://api.linkedin.com/rest/videos?action=finalizeUpload",
            payload={"finalizeUploadRequest": {"video": video_urn, "uploadToken": "", "uploadedPartIds": []}},
            headers=headers,
        )
        post_res = http_json(
            "POST",
            "https://api.linkedin.com/rest/posts",
            payload={
                "author": org_urn,
                "commentary": caption[:2900],
                "visibility": "PUBLIC",
                "distribution": {
                    "feedDistribution": "MAIN_FEED",
                    "targetEntities": [],
                    "thirdPartyDistributionChannels": [],
                },
                "content": {"media": {"title": "Brahmins TV Bulletin", "id": video_urn}},
                "lifecycleState": "PUBLISHED",
                "isReshareDisabledByAuthor": False,
            },
            headers=headers,
        )
        print(f"[OK] LinkedIn [Brahmins TV] -> {post_res.get('id', 'published')}")
    except Exception as e:
        print(f"[ERR] LinkedIn [Brahmins TV]: {e}")


def publish_youtube(title: str, description: str, video_path: str):
    if not (
        YOUTUBE_CLIENT_ID
        and YOUTUBE_CLIENT_SECRET
        and YOUTUBE_REFRESH_TOKEN
        and os.path.exists(video_path)
    ):
        print("[SKIP] YouTube credentials or video missing")
        return
    try:
        tok_data = urllib.parse.urlencode({
            "client_id": YOUTUBE_CLIENT_ID,
            "client_secret": YOUTUBE_CLIENT_SECRET,
            "refresh_token": YOUTUBE_REFRESH_TOKEN,
            "grant_type": "refresh_token",
        }).encode("utf-8")
        req_tok = urllib.request.Request("https://oauth2.googleapis.com/token", data=tok_data, method="POST")
        with urllib.request.urlopen(req_tok, timeout=20) as resp:
            access_token = json.loads(resp.read().decode("utf-8")).get("access_token")
        if not access_token:
            print("[ERR] YouTube token refresh failed")
            return
        meta = {
            "snippet": {
                "title": title[:95],
                "description": description[:4900],
                "categoryId": "25",
            },
            "status": {"privacyStatus": "public"},
        }
        init_headers = {
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Type": "video/mp4",
            "X-Upload-Content-Length": str(os.path.getsize(video_path)),
        }
        req_init = urllib.request.Request(
            "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status",
            data=json.dumps(meta).encode("utf-8"),
            headers=init_headers,
            method="POST",
        )
        with urllib.request.urlopen(req_init, timeout=30) as resp_init:
            upload_url = resp_init.headers.get("Location")
        if not upload_url:
            print("[ERR] YouTube resumable session missing Location")
            return
        with open(video_path, "rb") as f:
            vid_bytes = f.read()
        req_up = urllib.request.Request(
            upload_url,
            data=vid_bytes,
            headers={"Authorization": f"Bearer {access_token}", "Content-Type": "video/mp4"},
            method="PUT",
        )
        with urllib.request.urlopen(req_up, timeout=120) as resp_up:
            up_json = json.loads(resp_up.read().decode("utf-8", errors="ignore"))
        print(f"[OK] YouTube -> {up_json.get('id', 'uploaded')}")
    except Exception as e:
        print(f"[ERR] YouTube: {e}")


def record_published_items(items: list[dict], dt: datetime):
    used = load_json(USED_HEADLINES_FILE, {"used_ids": [], "used_titles": [], "entries": []})
    cutoff = dt - timedelta(hours=USED_RETENTION_HOURS)
    kept_entries = []
    for ent in (used.get("entries") or []):
        ts = ent.get("published_at", "")
        try:
            if datetime.fromisoformat(ts) >= cutoff:
                kept_entries.append(ent)
        except Exception:
            pass
    for it in items:
        kept_entries.append({
            "story_id": it.get("story_id", ""),
            "title": it.get("title", ""),
            "published_at": dt.isoformat(),
        })
    save_json(USED_HEADLINES_FILE, {
        "used_ids": [e["story_id"] for e in kept_entries if e.get("story_id")][-500:],
        "used_titles": [e["title"] for e in kept_entries if e.get("title")][-500:],
        "entries": kept_entries[-500:],
    })


def main():
    dt = now_ist()
    manifest = load_json(MANIFEST_FILE, None)
    if not isinstance(manifest, dict) or not (manifest.get("items") or []):
        print(f"[WARN] Missing or empty manifest: {MANIFEST_FILE}")
        return
    video_path = manifest.get("output_video") or OUTPUT_MP4
    if not os.path.exists(video_path):
        print(f"[WARN] Video file not found: {video_path}")
        return
    items = manifest["items"]
    caption = build_caption(manifest)
    video_url = get_release_video_url(manifest)
    lead_title = items[0].get("viral_title") or items[0].get("title") or "Brahmins TV Bulletin"
    publish_facebook_pages(manifest, caption, video_url)
    publish_instagram_reel(caption, video_url)
    publish_linkedin_brahminstv(caption, video_path)
    publish_youtube(lead_title, caption, video_path)
    record_published_items(items, dt)
    print(f"[OK] Published bulletin with {len(items)} items.")


if __name__ == "__main__":
    main()
