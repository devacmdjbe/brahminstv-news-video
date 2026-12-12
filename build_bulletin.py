#!/usr/bin/env python3
"""
============================================================================
BRAHMINS TV — VIRAL VISUAL TREAT TOP NEWS BULLETIN BUILDER
============================================================================
"""

import asyncio
import email.utils
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from PIL import Image, ImageDraw, ImageEnhance, ImageFont

IST = timezone(timedelta(hours=5, minutes=30))
TARGET_MAX_ITEMS = int(os.getenv("TARGET_MAX_ITEMS", "25"))
MAX_CLIP_SECONDS = float(os.getenv("MAX_CLIP_SECONDS", "7.5"))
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

DEFAULT_RSS_FEEDS = [
    "https://feeds.bbci.co.uk/news/rss.xml",
    "https://feeds.bbci.co.uk/news/world/rss.xml",
    "https://feeds.bbci.co.uk/news/technology/rss.xml",
    "https://feeds.bbci.co.uk/news/science_and_environment/rss.xml",
    "https://www.thehindu.com/news/national/feeder/default.rss",
    "https://www.thehindu.com/sci-tech/feeder/default.rss",
    "https://timesofindia.indiatimes.com/rssfeedstopstories.cms",
    "https://timesofindia.indiatimes.com/rssfeeds/66949542.cms",
    "https://indianexpress.com/section/india/feed/",
    "https://indianexpress.com/section/technology/feed/",
    "https://www.aljazeera.com/xml/rss/all.xml",
    "https://www.cnbc.com/id/100003114/device/rss/rss.html",
]

VOICES = [
    os.getenv("TTS_VOICE_1", "en-IN-NeerjaNeural"),
    os.getenv("TTS_VOICE_2", "en-IN-PrabhatNeural"),
    os.getenv("TTS_VOICE_3", "en-GB-SoniaNeural"),
    os.getenv("TTS_VOICE_4", "en-US-AriaNeural"),
    os.getenv("TTS_VOICE_5", "en-US-GuyNeural"),
]

CARD_THEMES = [
    {
        "layout": "poster_hero",
        "bg": (11, 14, 24),
        "badge_bg": (225, 29, 46),
        "badge_fg": (255, 255, 255),
        "pill_bg": (250, 204, 21),
        "pill_fg": (15, 15, 15),
    },
    {
        "layout": "clean_frame",
        "bg": (15, 17, 26),
        "badge_bg": (250, 204, 21),
        "badge_fg": (15, 15, 15),
        "pill_bg": (225, 29, 46),
        "pill_fg": (255, 255, 255),
    },
    {
        "layout": "bold_lower",
        "bg": (10, 18, 28),
        "badge_bg": (14, 165, 233),
        "badge_fg": (10, 15, 25),
        "pill_bg": (250, 204, 21),
        "pill_fg": (15, 15, 15),
    },
]

HOT_VIRAL_WORDS = {
    "viral": 16,
    "shock": 15,
    "shocking": 16,
    "stunning": 15,
    "bizarre": 16,
    "mystery": 15,
    "breakthrough": 16,
    "historic": 15,
    "record": 14,
    "alert": 13,
    "breaking": 13,
    "warning": 13,
    "secret": 14,
    "revealed": 13,
    "caught": 14,
    "rescue": 13,
    "miracle": 15,
    "ai": 12,
    "space": 13,
    "nasa": 13,
    "isro": 13,
    "india": 9,
    "chennai": 9,
    "tamil nadu": 9,
    "gold": 11,
    "billion": 10,
}

BORING_WORDS = [
    "tender",
    "corrigendum",
    "gazette",
    "routine",
    "committee",
    "transferred",
    "posting orders",
    "minutes of",
    "advisory",
    "quarterly results",
    "sensex",
    "nifty",
]

POLITICS_WORDS = [
    "election", "vote", "voter", "parliament", "mla", "mp", "minister",
    "bjp", "congress", "dmk", "aiadmk", "campaign", "opposition", "senate",
]

CINEMA_WORDS = [
    "box office", "movie", "film", "actor", "actress", "trailer", "teaser",
    "ott", "bollywood", "kollywood", "tollywood", "hollywood", "celebrity",
]

SPORTS_WORDS = [
    "cricket", "football", "soccer", "match", "ipl", "wicket", "goal",
    "tournament", "league", "player", "olympics",
]


def now_ist() -> datetime:
    return datetime.now(IST)


def slot_label_ist(dt: datetime) -> str:
    return "MORNING" if dt.hour < 13 else "EVENING"


def clean_text(text: str) -> str:
    if not text:
        return ""
    s = re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", str(text), flags=re.S)
    s = re.sub(r"<[^>]+>", " ", s)
    s = (
        s.replace("&amp;", "&")
        .replace("&quot;", '"')
        .replace("&#39;", "'")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
    )
    s = re.sub(r"\s+", " ", s).strip()
    for k, v in {"Ballari": "Bellary", "Mysuru": "Mysore", "Bengaluru": "Bangalore"}.items():
        s = re.sub(rf"\b{re.escape(k)}\b", v, s)
    return s


def parse_pub_date(raw_str: str, ref_dt: datetime) -> str:
    s = (raw_str or "").strip()
    if not s:
        return ref_dt.isoformat()
    try:
        dt = email.utils.parsedate_to_datetime(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=IST)
        return dt.astimezone(IST).isoformat()
    except Exception:
        pass
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=IST)
        return dt.astimezone(IST).isoformat()
    except Exception:
        return ref_dt.isoformat()


def _local_name(tag: str) -> str:
    return tag.split("}", 1)[-1].lower() if tag else ""


def _extract_rss_image(elem: ET.Element, desc_html: str) -> list[str]:
    urls = []
    for child in elem.iter():
        lname = _local_name(child.tag)
        if lname in ("enclosure", "content", "thumbnail"):
            u = (child.attrib.get("url") or "").strip()
            ctype = (child.attrib.get("type") or child.attrib.get("medium") or "").lower()
            if u and ("image" in ctype or not ctype or u.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))):
                if u not in urls:
                    urls.append(u)
    if desc_html:
        for m in re.findall(r'<img[^>]+src=["\']([^"\']+)["\']', desc_html, flags=re.I):
            u = m.strip()
            if u and u not in urls:
                urls.append(u)
    return urls


def fetch_rss_items(ref_dt: datetime) -> list[dict]:
    extra_env = os.getenv("RSS_FEEDS", "").strip()
    feed_urls = []
    if extra_env:
        for part in re.split(r"[\n,;]+", extra_env):
            u = part.strip()
            if u and u not in feed_urls:
                feed_urls.append(u)
    for u in DEFAULT_RSS_FEEDS:
        if u not in feed_urls:
            feed_urls.append(u)

    items = []
    seen_ids = set()

    for f_idx, feed_url in enumerate(feed_urls):
        try:
            req = Request(
                feed_url,
                headers={
                    "User-Agent": "Mozilla/5.0 (compatible; BrahminsTV-RSSBot/2.0)",
                    "Accept": "application/rss+xml, application/xml, text/xml, */*",
                },
            )
            with urlopen(req, timeout=15) as resp:
                xml_bytes = resp.read()
            if not xml_bytes or len(xml_bytes) < 50:
                continue
            root = ET.fromstring(xml_bytes)
            entries = [el for el in root.iter() if _local_name(el.tag) in ("item", "entry")]

            loaded_here = 0
            for e_idx, entry in enumerate(entries):
                title = ""
                summary = ""
                link = ""
                guid = ""
                pub_raw = ""
                cat = "TRENDING"
                raw_desc = ""

                for ch in entry:
                    ln = _local_name(ch.tag)
                    txt = "".join(ch.itertext()).strip()
                    if ln == "title" and not title:
                        title = clean_text(txt)
                    elif ln in ("description", "summary", "content") and not summary:
                        raw_desc = txt
                        summary = clean_text(txt)
                    elif ln == "link":
                        href = (ch.attrib.get("href") or "").strip()
                        link = href or txt
                    elif ln in ("guid", "id") and not guid:
                        guid = txt
                    elif ln in ("pubdate", "published", "updated") and not pub_raw:
                        pub_raw = txt
                    elif ln == "category" and txt and cat == "TRENDING":
                        cat = clean_text(txt).upper()[:18]

                if len(title) < 10:
                    continue
                if not summary:
                    summary = title
                if len(summary) > 150:
                    summary = summary[:147].rsplit(" ", 1)[0] + "..."

                img_candidates = _extract_rss_image(entry, raw_desc)
                if not img_candidates:
                    continue

                story_id = guid or link or f"RSS-{f_idx}-{e_idx}-{abs(hash(title)) % 100000}"
                if story_id in seen_ids:
                    continue
                seen_ids.add(story_id)

                items.append({
                    "story_id": story_id,
                    "title": title,
                    "summary": summary,
                    "category": cat,
                    "link": link,
                    "image_url": img_candidates[0],
                    "image_candidates": img_candidates,
                    "published_at": parse_pub_date(pub_raw, ref_dt),
                    "feed_url": feed_url,
                })
                loaded_here += 1

            print(f"[RSS] {loaded_here} photo stories from {feed_url}")
        except Exception as exc:
            print(f"[RSS] Skipped {feed_url}: {exc}")

    return items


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


def normalize_tokens(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9]{3,}", (text or "").lower())
    stop = {
        "the", "and", "for", "with", "from", "that", "this", "after", "over",
        "into", "news", "india", "says", "report", "new", "video", "watch",
    }
    return {w for w in words if w not in stop}


def is_duplicate(cand: dict, chosen: list[dict]) -> bool:
    c_tok = normalize_tokens(f"{cand['title']} {cand['summary']}")
    if not c_tok:
        return True
    c_title_clean = re.sub(r"[^a-z0-9 ]+", "", cand["title"].lower()).strip()
    for ch in chosen:
        if ch["story_id"] == cand["story_id"]:
            return True
        ch_title_clean = re.sub(r"[^a-z0-9 ]+", "", ch["title"].lower()).strip()
        if c_title_clean == ch_title_clean:
            return True
        s_tok = normalize_tokens(f"{ch['title']} {ch['summary']}")
        if s_tok:
            overlap = len(c_tok & s_tok) / max(1, min(len(c_tok), len(s_tok)))
            if overlap >= 0.50:
                return True
    return False


def classify_beat(blob: str) -> str:
    pol = sum(1 for w in POLITICS_WORDS if re.search(rf"\b{re.escape(w)}\b", blob))
    cin = sum(1 for w in CINEMA_WORDS if re.search(rf"\b{re.escape(w)}\b", blob))
    spt = sum(1 for w in SPORTS_WORDS if re.search(rf"\b{re.escape(w)}\b", blob))
    top_beat = max([("politics", pol), ("cinema", cin), ("sports", spt)], key=lambda x: x[1])
    return top_beat[0] if top_beat[1] > 0 else "hot_mix"


def score_hot_story(item: dict, idx_order: int) -> tuple[float, str]:
    blob = f"{item['title']} {item['summary']} {item['category']}".lower()
    beat = classify_beat(blob)
    score = 50.0 + max(0.0, 15.0 - idx_order * 0.25)

    for kw, pts in HOT_VIRAL_WORDS.items():
        if re.search(rf"\b{re.escape(kw)}\b", blob):
            score += pts

    for bw in BORING_WORDS:
        if bw in blob:
            score -= 25.0

    if beat == "politics":
        score -= 18.0
    elif beat == "cinema":
        score -= 16.0
    elif beat == "sports":
        score -= 16.0
    else:
        score += 12.0

    return round(score, 2), beat


def make_headline(item: dict) -> str:
    base = re.sub(r"\s*[-|–]\s*[A-Za-z0-9 .&']+$", "", item["title"]).strip()
    words = base.split()
    if len(words) > 10:
        base = " ".join(words[:10]) + "..."
    return base


def build_narration(item: dict, is_hook: bool, slot_label: str, total_n: int) -> str:
    t = item["title"].rstrip(".!?")
    s = item["summary"].rstrip(".!?")
    if s.lower() == t.lower() or len(s) < 12:
        line = t
    else:
        first_sentence = re.split(r"(?<=[.!?])\s+", s)[0].strip()
        line = f"{t}. {first_sentence}" if first_sentence.lower() not in t.lower() else t
    if is_hook:
        return f"Brahmins TV {slot_label} Viral Visual Treat Top {total_n} News Bulletin. {line}."
    return f"{line}."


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


def wrap_all_words(draw: ImageDraw.ImageDraw, text: str, font, max_w: int) -> list[str]:
    words = (text or "").split()
    if not words:
        return []
    lines = []
    cur = words[0]
    for w in words[1:]:
        test = f"{cur} {w}"
        box = draw.textbbox((0, 0), test, font=font)
        if (box[2] - box[0]) <= max_w:
            cur = test
        else:
            lines.append(cur)
            cur = w
    lines.append(cur)
    return lines


def download_image(candidates: list[str], out_path: str) -> str:
    for url in candidates:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https"):
            continue
        try:
            req = Request(url, headers={"User-Agent": "Mozilla/5.0 BTV-Bulletin/2.0"})
            with urlopen(req, timeout=12) as resp:
                ctype = (resp.headers.get("Content-Type") or "").lower()
                if "image" not in ctype and not parsed.path.lower().endswith(
                    (".jpg", ".jpeg", ".png", ".webp")
                ):
                    continue
                data = resp.read()
                if len(data) < 5000:
                    continue
                with open(out_path, "wb") as f:
                    f.write(data)
            with Image.open(out_path) as im:
                im.verify()
            with Image.open(out_path) as im2:
                # Reject tiny/banner-like strips or low-res icons
                if im2.width < 320 or im2.height < 180:
                    continue
            return url
        except Exception:
            continue
    return ""


def _smart_crop(im: Image.Image, tw: int, th: int) -> Image.Image:
    # Overscan slightly so zoompan never exposes edges, biasing top/center to protect faces
    sr = im.width / max(1, im.height)
    tr = tw / max(1, th)
    if sr > tr:
        nh = th
        nw = max(1, int(nh * sr))
    else:
        nw = tw
        nh = max(1, int(nw / max(0.01, sr)))
    resized = im.resize((nw, nh), Image.Resampling.LANCZOS)
    left = max(0, (nw - tw) // 2)
    top = max(0, int((nh - th) * 0.22))
    return resized.crop((left, top, left + tw, top + th))


def _gradient_overlay(canvas: Image.Image, start_y: int, end_y: int, rgb: tuple[int, int, int]):
    ov = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)
    span = max(1, end_y - start_y)
    for y in range(start_y, end_y):
        alpha = int(min(248, ((y - start_y) / span) ** 1.25 * 248))
        od.line([(0, y), (WIDTH, y)], fill=(rgb[0], rgb[1], rgb[2], alpha))
    merged = Image.alpha_composite(canvas.convert("RGBA"), ov)
    canvas.paste(merged.convert("RGB"))


def render_card(item: dict, idx: int, total_n: int, img_path: str, out_jpg: str):
    theme = CARD_THEMES[idx % len(CARD_THEMES)]
    canvas = Image.new("RGB", (WIDTH, HEIGHT), theme["bg"])

    with Image.open(img_path) as raw_im:
        im = ImageEnhance.Contrast(raw_im.convert("RGB")).enhance(1.06)
        cover = _smart_crop(im, WIDTH, HEIGHT)
        canvas.paste(cover, (0, 0))

    _gradient_overlay(canvas, 560, HEIGHT, theme["bg"])
    draw = ImageDraw.Draw(canvas)

    # Top sleek header strip: #rank + category + BTV
    draw.rounded_rectangle([28, 28, WIDTH - 28, 76], radius=12, fill=(10, 12, 20))
    draw.rounded_rectangle([38, 36, 134, 68], radius=8, fill=theme["pill_bg"])
    draw.text((50, 42), f"#{idx + 1} OF {total_n}", font=load_font(18, bold=True), fill=theme["pill_fg"])

    cat_txt = item["category"][:18]
    draw.text((148, 42), cat_txt, font=load_font(18, bold=True), fill=(240, 244, 250))
    draw.text((WIDTH - 145, 42), "BRAHMINS TV", font=load_font(18, bold=True), fill=(250, 204, 21))

    # Crisp headline + single-line sub-kicker in lower third (no heavy text wall)
    y = 835
    f_head = load_font(42, bold=True)
    head_lines = wrap_all_words(draw, item["viral_title"], f_head, WIDTH - 64)[:3]
    for line in head_lines:
        draw.text((34, y + 2), line, font=f_head, fill=(0, 0, 0))
        draw.text((32, y), line, font=f_head, fill=(255, 255, 255))
        y += 50

    y += 8
    f_sub = load_font(23, bold=False)
    sub_lines = wrap_all_words(draw, item["summary"], f_sub, WIDTH - 64)[:2]
    for sline in sub_lines:
        draw.text((32, y), sline, font=f_sub, fill=(215, 222, 235))
        y += 30

    # Slim progress bar at bottom
    prog = max(0.04, (idx + 1) / max(1, total_n))
    draw.rectangle([0, HEIGHT - 10, WIDTH, HEIGHT], fill=(25, 30, 44))
    draw.rectangle([0, HEIGHT - 10, int(WIDTH * prog), HEIGHT], fill=theme["badge_bg"])

    canvas.save(out_jpg, "JPEG", quality=88, optimize=True)


async def synth_tts(text: str, voice: str, out_mp3: str) -> bool:
    try:
        import edge_tts

        comm = edge_tts.Communicate(text=text, voice=voice, rate="+12%")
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
        return val if val > 0.5 else 5.5
    except Exception:
        return 5.5


def build_clip(jpg_path: str, mp3_path: str | None, out_mp4: str, idx: int) -> float:
    zoom_speed = 0.0007 if idx % 2 == 0 else 0.0005
    if mp3_path and os.path.exists(mp3_path):
        raw_dur = probe_duration(mp3_path)
        dur = min(MAX_CLIP_SECONDS, max(3.5, raw_dur + 0.25))
        frames = max(24, int(math.ceil(dur * FPS)))
        vf = (
            f"zoompan=z='min(zoom+{zoom_speed},1.12)':x='iw/2-(iw/zoom/2)':y='ih/5-(ih/zoom/5)'"
            f":d={frames}:s={WIDTH}x{HEIGHT}:fps={FPS},format=yuv420p"
        )
        cmd = [
            "ffmpeg", "-y", "-loop", "1", "-i", jpg_path, "-i", mp3_path,
            "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", VIDEO_CRF,
            "-maxrate", VIDEO_MAXRATE, "-bufsize", VIDEO_BUFSIZE,
            "-c:a", "aac", "-b:a", AUDIO_BITRATE, "-ac", "1",
            "-af", f"apad,atrim=0:{dur:.2f}",
            "-t", f"{dur:.2f}", "-movflags", "+faststart", out_mp4,
        ]
    else:
        dur = 5.5
        frames = int(dur * FPS)
        vf = (
            f"zoompan=z='min(zoom+{zoom_speed},1.12)':x='iw/2-(iw/zoom/2)':y='ih/5-(ih/zoom/5)'"
            f":d={frames}:s={WIDTH}x{HEIGHT}:fps={FPS},format=yuv420p"
        )
        cmd = [
            "ffmpeg", "-y", "-loop", "1", "-i", jpg_path,
            "-f", "lavfi", "-i", "anullsrc=channel_layout=mono:sample_rate=24000",
            "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", VIDEO_CRF,
            "-maxrate", VIDEO_MAXRATE, "-bufsize", VIDEO_BUFSIZE,
            "-c:a", "aac", "-b:a", AUDIO_BITRATE, "-ac", "1",
            "-t", f"{dur:.2f}", "-movflags", "+faststart", out_mp4,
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
        "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", list_txt,
        "-c:v", "libx264", "-preset", "veryfast", "-crf", VIDEO_CRF,
        "-maxrate", VIDEO_MAXRATE, "-bufsize", VIDEO_BUFSIZE,
        "-c:a", "aac", "-b:a", AUDIO_BITRATE, "-ac", "1",
        "-movflags", "+faststart", out_mp4,
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    dt = now_ist()
    slot_label = slot_label_ist(dt)
    rss_pool = fetch_rss_items(dt)
    if not rss_pool:
        print("[SKIP] No RSS stories with images available; skipping dummy video generation.")
        sys.exit(0)

    used_data = load_json_safe(USED_HEADLINES_FILE, {"used_ids": [], "used_titles": []})
    used_ids = set(used_data.get("used_ids") or [])
    used_titles = {t.lower().strip() for t in (used_data.get("used_titles") or [])}

    fresh_pool = [
        it for it in rss_pool
        if it["story_id"] not in used_ids and it["title"].lower().strip() not in used_titles
    ]
    if len(fresh_pool) < 8:
        fresh_pool = rss_pool

    ranked = []
    for idx_ord, it in enumerate(fresh_pool):
        sc, beat = score_hot_story(it, idx_ord)
        c = dict(it)
        c["viral_score"] = sc
        c["beat"] = beat
        ranked.append(c)
    ranked.sort(key=lambda x: x["viral_score"], reverse=True)

    cap_per_heavy_beat = max(3, TARGET_MAX_ITEMS // 5)
    beat_counts = {"politics": 0, "cinema": 0, "sports": 0, "hot_mix": 0}

    work_dir = tempfile.mkdtemp(prefix="btv_rss_")
    finalized = []
    rendered_items = []
    clip_paths = []
    total_dur = 0.0

    try:
        for cand in ranked:
            if len(finalized) >= TARGET_MAX_ITEMS:
                break
            if is_duplicate(cand, finalized):
                continue
            b = cand.get("beat", "hot_mix")
            if b in ("politics", "cinema", "sports") and beat_counts[b] >= cap_per_heavy_beat:
                continue
            img_local = os.path.join(work_dir, f"img_{len(finalized)}.bin")
            resolved_url = download_image(cand.get("image_candidates") or [], img_local)
            if not resolved_url:
                continue
            beat_counts[b] = beat_counts.get(b, 0) + 1
            c = dict(cand)
            c["local_img"] = img_local
            c["resolved_img"] = resolved_url
            finalized.append(c)

        if not finalized:
            print("[SKIP] Zero RSS images could be downloaded; skipping dummy video generation.")
            sys.exit(0)

        final_n = len(finalized)
        stamp = dt.strftime("%d %b %Y • %I:%M %p IST")
        bulletin_title = f"Viral Visual Treat Top {final_n} News Bulletin ({slot_label} • {stamp})"

        for i, item in enumerate(finalized):
            is_hook = i == 0
            item["viral_title"] = make_headline(item)
            item["narration"] = build_narration(item, is_hook, slot_label, final_n)

            jpg_path = os.path.join(work_dir, f"card_{i}.jpg")
            render_card(item, i, final_n, item["local_img"], jpg_path)

            mp3_path = os.path.join(work_dir, f"tts_{i}.mp3")
            voice = VOICES[i % len(VOICES)]
            tts_ok = asyncio.run(synth_tts(item["narration"], voice, mp3_path))

            clip_mp4 = os.path.join(work_dir, f"clip_{i}.mp4")
            dur = build_clip(jpg_path, mp3_path if tts_ok else None, clip_mp4, i)
            clip_paths.append(clip_mp4)
            total_dur += dur

            rendered_items.append({
                "rank": i + 1,
                "story_id": item["story_id"],
                "beat": item["beat"],
                "is_hook": is_hook,
                "viral_score": item["viral_score"],
                "category": item["category"],
                "title": item["title"],
                "viral_title": item["viral_title"],
                "summary": item["summary"],
                "narration": item["narration"],
                "image_url": item["resolved_img"],
                "link": item.get("link", ""),
                "published_at": item["published_at"],
                "duration_seconds": round(dur, 2),
            })

        concat_clips(clip_paths, OUTPUT_MP4, work_dir)
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)

    manifest = {
        "bulletin_id": f"BTV-TOP{final_n}-{dt.strftime('%Y%m%d-%H%M')}",
        "bulletin_title": bulletin_title,
        "top_count": final_n,
        "slot": slot_label,
        "generated_at": dt.isoformat(),
        "output_video": OUTPUT_MP4,
        "file_size_bytes": os.path.getsize(OUTPUT_MP4) if os.path.exists(OUTPUT_MP4) else 0,
        "total_rendered": final_n,
        "total_duration_seconds": round(total_dur, 2),
        "lead_story": rendered_items[0]["viral_title"],
        "items": rendered_items,
    }
    save_json_safe(MANIFEST_FILE, manifest)
    print(f"[OK] Built {bulletin_title} -> {OUTPUT_MP4} ({final_n} cards, {total_dur:.1f}s)")


if __name__ == "__main__":
    main()
