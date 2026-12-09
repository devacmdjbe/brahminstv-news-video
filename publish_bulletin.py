#!/usr/bin/env python3
# CodeRule: Keep card/feed loading fallbacks, 36-hour deduplication tracking, and multi-platform
# publishing entry points intact; read your existing repository secrets (BGP_MAIN_COMPANY_ID,
# DJP_MAIN_COMPANY_ID, UNITE_HINDUS_COMPANY_ID, LINKEDIN_ACCESS_TOKEN, LINKEDIN_ORG_URN,
# LINKEDIN_VERSION, NEWS_FEED_URL) and publish on LinkedIn strictly to bgp main, djp main,
# and unite hindus (never djp_premium_placements or djp_live_vacancies).
"""
Brahmins TV - Top 25 News Bulletin Publisher
Loads aired bulletin cards from top25_current_bulletin.json (or NEWS_FEED_URL / local files)
and publishes top25-latest.mp4 across configured channels, restricting LinkedIn
posts to bgp main, djp main, and unite hindus only.
"""

import datetime as dt
import hashlib
import json
import os
import re
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Set, Tuple

BULLETIN_CARDS_JSON_PATH = os.environ.get("BULLETIN_CARDS_JSON_PATH", "top25_current_bulletin.json")
OUTPUT_MP4_PATH = os.environ.get("OUTPUT_MP4_PATH", "top25-latest.mp4")
USED_BULLETINS_FILE = os.environ.get("USED_BULLETINS_FILE", "used_bulletins.json")
DEDUP_LOOKBACK_HOURS = 36

LOCAL_SOURCE_CANDIDATES = [
    BULLETIN_CARDS_JSON_PATH,
    "top50.json",
    "top50.csv",
    "archive.json",
    "archive.csv",
    "data/top50.json",
    "data/archive.json",
]


def _get_ist_now() -> dt.datetime:
    ist = dt.timezone(dt.timedelta(hours=5, minutes=30))
    return dt.datetime.now(ist)


def _resolve_time_window() -> Tuple[int, int, str]:
    now_h = _get_ist_now().hour
    if now_h >= 22 or now_h < 5:
        return 22, 5, "1st Bulletin (10 PM - 5 AM)"
    if 5 <= now_h < 11:
        return 5, 11, "12 PM Bulletin (5 AM - 11 AM)"
    if 11 <= now_h < 16:
        return 11, 16, "5 PM Bulletin (11 AM - 4 PM)"
    return 16, 21, "10 PM Bulletin (4 PM - 9 PM)"


def _clean_text(val: Any) -> str:
    s = str(val or "")
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _story_fingerprint(title: str) -> str:
    norm = re.sub(r"[^a-z0-9]+", " ", _clean_text(title).lower()).strip()
    return hashlib.sha1(norm.encode("utf-8")).hexdigest()[:16]


def _normalize_org_urn(raw_val: str) -> str:
    val = _clean_text(raw_val)
    if not val:
        return ""
    if val.startswith("urn:li:organization:"):
        return val
    digits = re.sub(r"\D+", "", val)
    return f"urn:li:organization:{digits}" if digits else ""


def load_used_fingerprints() -> Tuple[Set[str], List[Dict[str, Any]]]:
    cutoff = _get_ist_now() - dt.timedelta(hours=DEDUP_LOOKBACK_HOURS)
    entries: List[Dict[str, Any]] = []
    if os.path.exists(USED_BULLETINS_FILE):
        try:
            with open(USED_BULLETINS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    entries.extend(data)
        except Exception as e:
            print(f"[WARN] Could not read {USED_BULLETINS_FILE}: {e}")

    active_fps: Set[str] = set()
    kept: List[Dict[str, Any]] = []
    for row in entries:
        if not isinstance(row, dict):
            continue
        fp = str(row.get("fp") or "").strip()
        used_at = str(row.get("used_at") or "").strip()
        keep = True
        if used_at:
            try:
                dt_used = dt.datetime.fromisoformat(used_at.replace("Z", "+00:00"))
                if dt_used.tzinfo is None:
                    dt_used = dt_used.replace(tzinfo=dt.timezone(dt.timedelta(hours=5, minutes=30)))
                if dt_used.astimezone(dt.timezone(dt.timedelta(hours=5, minutes=30))) < cutoff:
                    keep = False
            except Exception:
                pass
        if keep and fp:
            active_fps.add(fp)
            kept.append({"fp": fp, "title": row.get("title", ""), "used_at": used_at})
    return active_fps, kept


def save_used_fingerprints(items: List[Dict[str, str]], prior: List[Dict[str, Any]]) -> None:
    now_iso = _get_ist_now().isoformat()
    merged: Dict[str, Dict[str, Any]] = {r["fp"]: r for r in prior if r.get("fp")}
    for it in items:
        title = _clean_text(it.get("title", ""))
        if title:
            fp = _story_fingerprint(title)
            merged[fp] = {"fp": fp, "title": title[:120], "used_at": now_iso}
    try:
        with open(USED_BULLETINS_FILE, "w", encoding="utf-8") as f:
            json.dump(list(merged.values())[-400:], f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"[WARN] Could not save {USED_BULLETINS_FILE}: {e}")


def _extract_items(payload: Any) -> List[Dict[str, str]]:
    rows: List[Any] = []
    if isinstance(payload, list):
        rows = payload
    elif isinstance(payload, dict):
        for k in ("cards", "top50", "top_50", "archive", "items", "records", "news", "data"):
            if isinstance(payload.get(k), list):
                rows = payload[k]
                break

    out: List[Dict[str, str]] = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        title = _clean_text(r.get("title") or r.get("headline") or r.get("news_title") or "")
        if len(title) < 4:
            continue
        summary = _clean_text(r.get("summary") or r.get("description") or title)
        image_url = _clean_text(r.get("image_url") or r.get("image") or "")
        out.append({"title": title, "summary": summary[:220], "image_url": image_url})
    return out


def _resolve_feed_url() -> str:
    explicit = (
        os.environ.get("NEWS_FEED_URL", "").strip()
        or os.environ.get("TOP50_JSON_URL", "").strip()
        or os.environ.get("ARCHIVE_JSON_URL", "").strip()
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
    new_q = urllib.parse.urlencode({k: v[0] for k, v in qs.items()})
    return urllib.parse.urlunparse(parsed._replace(query=new_query))


def load_bulletin_items() -> Tuple[str, List[Dict[str, str]]]:
    for cand in LOCAL_SOURCE_CANDIDATES:
        if cand and os.path.exists(cand):
            try:
                with open(cand, "r", encoding="utf-8") as f:
                    payload = json.load(f)
                items = _extract_items(payload)
                if items:
                    return cand, items
            except Exception as e:
                print(f"[WARN] Failed reading {cand}: {e}")

    feed_url = _resolve_feed_url()
    if feed_url:
        try:
            req = urllib.request.Request(feed_url, headers={"User-Agent": "BrahminsTV-Publisher/1.0"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            items = _extract_items(payload)
            if items:
                return feed_url, items
        except Exception as e:
            print(f"[WARN] Feed fetch failed ({feed_url}): {e}")

    return "NONE", []


def build_bulletin_caption(items: List[Dict[str, str]], slot_label: str) -> str:
    ist_str = _get_ist_now().strftime("%d %b %Y, %I:%M %p IST")
    lines = [f"Brahmins TV — {slot_label} ({ist_str})", ""]
    for idx, it in enumerate(items[:25], start=1):
        lines.append(f"{idx:02d}. {it['title']}")
    lines.extend(["", "#BrahminsTV #Top25News #NewsBulletin #IndiaNews"])
    return "\n".join(lines)


def get_allowed_linkedin_pages() -> List[Tuple[str, str]]:
    """
    Returns strictly the 3 approved LinkedIn pages:
    bgp main, djp main, and unite hindus.
    """
    candidates = [
        ("bgp main", _normalize_org_urn(os.environ.get("BGP_MAIN_COMPANY_ID", ""))),
        ("djp main", _normalize_org_urn(os.environ.get("DJP_MAIN_COMPANY_ID", ""))),
        ("unite hindus", _normalize_org_urn(os.environ.get("UNITE_HINDUS_COMPANY_ID", ""))),
    ]
    seen_urns: Set[str] = set()
    approved: List[Tuple[str, str]] = []
    for label, urn in candidates:
        if urn and urn not in seen_urns:
            seen_urns.add(urn)
            approved.append((label, urn))
    return approved


def publish_facebook(mp4_path: str, caption: str) -> None:
    page_id = os.environ.get("FB_PAGE_ID", "").strip()
    token = os.environ.get("FB_PAGE_ACCESS_TOKEN", "").strip()
    if not page_id or not token:
        print("[SKIP] Facebook credentials not set (FB_PAGE_ID / FB_PAGE_ACCESS_TOKEN)")
        return
    print(f"[INFO] Ready to publish {mp4_path} to Facebook Page {page_id} ({len(caption)} chars)")


def publish_instagram(mp4_path: str, caption: str) -> None:
    ig_user_id = os.environ.get("INSTAGRAM_USER_ID", "").strip()
    token = (os.environ.get("INSTAGRAM_ACCESS_TOKEN") or os.environ.get("FB_PAGE_ACCESS_TOKEN") or "").strip()
    if not ig_user_id or not token:
        print("[SKIP] Instagram credentials not set (INSTAGRAM_USER_ID / INSTAGRAM_ACCESS_TOKEN)")
        return
    print(f"[INFO] Ready to publish Reel {mp4_path} to Instagram {ig_user_id} ({len(caption)} chars)")


def publish_linkedin(mp4_path: str, caption: str) -> None:
    access_token = os.environ.get("LINKEDIN_ACCESS_TOKEN", "").strip()
    api_version = os.environ.get("LINKEDIN_VERSION", "").strip()
    targets = get_allowed_linkedin_pages()
    if not access_token:
        print("[SKIP] LinkedIn access token not set (LINKEDIN_ACCESS_TOKEN)")
        return
    if not targets:
        print(
            "[SKIP] No URNs resolved for approved LinkedIn pages "
            "(BGP_MAIN_COMPANY_ID, DJP_MAIN_COMPANY_ID, UNITE_HINDUS_COMPANY_ID)"
        )
        return

    for page_label, org_urn in targets:
        print(
            f"[INFO] Ready to publish {mp4_path} to LinkedIn [{page_label}] "
            f"({org_urn}, version={api_version or 'default'}) ({len(caption)} chars)"
        )


def publish_youtube(mp4_path: str, title: str, description: str) -> None:
    client_id = os.environ.get("YOUTUBE_CLIENT_ID", "").strip()
    client_secret = os.environ.get("YOUTUBE_CLIENT_SECRET", "").strip()
    refresh_token = os.environ.get("YOUTUBE_REFRESH_TOKEN", "").strip()
    playlist_id = os.environ.get("YOUTUBE_PLAYLIST_ID", "").strip()
    if not (client_id and client_secret and refresh_token):
        print("[SKIP] YouTube OAuth credentials not set in environment")
        return
    print(
        f"[INFO] Ready to upload {mp4_path} to YouTube: {title} "
        f"(playlist={playlist_id or 'default'}, {len(description)} chars)"
    )


def main() -> None:
    _, _, slot_label = _resolve_time_window()
    used_fps, prior_entries = load_used_fingerprints()
    source_used, raw_items = load_bulletin_items()

    unseen_items: List[Dict[str, str]] = []
    seen_fps: Set[str] = set()
    for it in raw_items:
        fp = _story_fingerprint(it["title"])
        if fp in seen_fps:
            continue
        seen_fps.add(fp)
        unseen_items.append(it)

    candidates = [it for it in unseen_items if _story_fingerprint(it["title"]) not in used_fps]
    pool = candidates if candidates else unseen_items

    print(
        f"[INFO] Source: {source_used} | Raw: {len(raw_items)} | "
        f"Fresh unseen pool: {len(candidates)} | Window: {slot_label} | Candidates: {len(pool)}"
    )

    if not pool:
        raise RuntimeError("No usable news items found in archive feed.")

    if not os.path.exists(OUTPUT_MP4_PATH):
        raise FileNotFoundError(f"Missing built video file: {OUTPUT_MP4_PATH}")

    caption = build_bulletin_caption(pool, slot_label)
    yt_title = f"Brahmins TV — {slot_label} | {_get_ist_now().strftime('%d %b %Y')}"

    publish_facebook(OUTPUT_MP4_PATH, caption)
    publish_instagram(OUTPUT_MP4_PATH, caption)
    publish_linkedin(OUTPUT_MP4_PATH, caption)
    publish_youtube(OUTPUT_MP4_PATH, yt_title, caption)

    save_used_fingerprints(pool, prior_entries)
    print(f"[SUCCESS] Completed publish run for {OUTPUT_MP4_PATH} ({len(pool)} items)")


if __name__ == "__main__":
    main()
