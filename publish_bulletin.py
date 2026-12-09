#!/usr/bin/env python3
# CodeRule: Keep card/feed loading fallbacks, 36-hour deduplication tracking, and multi-platform
# publishing entry points intact; restrict LinkedIn publishing strictly to bgp main, djp main,
# and unite hindus (never djp_premium_placements or djp_live_vacancies) and perform live API uploads.
"""
Brahmins TV - Top 25 News Bulletin Publisher
Loads aired bulletin cards from top25_current_bulletin.json (or NEWS_FEED_URL / local files)
and publishes top25-latest.mp4 to Facebook, Instagram, LinkedIn (bgp main, djp main,
unite hindus only), and YouTube.
"""

import datetime as dt
import hashlib
import json
import mimetypes
import os
import re
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any, Dict, List, Optional, Set, Tuple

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


def _http_json(
    method: str,
    url: str,
    headers: Optional[Dict[str, str]] = None,
    body_obj: Optional[Dict[str, Any]] = None,
    raw_bytes: Optional[bytes] = None,
    timeout: int = 60,
) -> Tuple[int, Dict[str, Any], str]:
    hdrs = dict(headers or {})
    data: Optional[bytes] = raw_bytes
    if body_obj is not None:
        data = json.dumps(body_obj).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = resp.getcode() or 200
            txt = resp.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(txt) if txt.strip() else {}
            except Exception:
                parsed = {}
            return status, parsed if isinstance(parsed, dict) else {}, txt
    except urllib.error.HTTPError as e:
        status = e.code
        txt = e.read().decode("utf-8", errors="replace") if e.fp else str(e)
        try:
            parsed = json.loads(txt) if txt.strip() else {}
        except Exception:
            parsed = {}
        return status, parsed if isinstance(parsed, dict) else {}, txt
    except Exception as e:
        return 0, {}, str(e)


def _encode_multipart(fields: Dict[str, str], file_field: str, file_path: str) -> Tuple[bytes, str]:
    boundary = f"----BrahminsTVBoundary{uuid.uuid4().hex}"
    crlf = "\r\n"
    parts: List[bytes] = []

    for k, v in fields.items():
        parts.append(
            (
                f"--{boundary}{crlf}"
                f'Content-Disposition: form-data; name="{k}"{crlf}{crlf}'
                f"{v}{crlf}"
            ).encode("utf-8")
        )

    filename = os.path.basename(file_path)
    ctype = mimetypes.guess_type(filename)[0] or "video/mp4"
    with open(file_path, "rb") as f:
        file_bytes = f.read()

    parts.append(
        (
            f"--{boundary}{crlf}"
            f'Content-Disposition: form-data; name="{file_field}"; filename="{filename}"{crlf}'
            f"Content-Type: {ctype}{crlf}{crlf}"
        ).encode("utf-8")
    )
    parts.append(file_bytes)
    parts.append(f"{crlf}--{boundary}--{crlf}".encode("utf-8"))
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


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
    new_query = urllib.parse.urlencode({k: v[0] for k, v in qs.items()})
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

    body, ctype = _encode_multipart(
        {"access_token": token, "description": caption, "title": "Brahmins TV Top 25 News"},
        "source",
        mp4_path,
    )
    status, data, raw_txt = _http_json(
        "POST",
        f"https://graph-video.facebook.com/v21.0/{urllib.parse.quote(page_id)}/videos",
        headers={"Content-Type": ctype},
        raw_bytes=body,
        timeout=180,
    )
    if 200 <= status < 300:
        print(f"[OK] Facebook published video id={data.get('id') or data.get('video_id') or 'ok'}")
    else:
        print(f"[WARN] Facebook upload status={status}: {raw_txt[:300]}")


def publish_instagram(mp4_path: str, caption: str) -> None:
    ig_user_id = os.environ.get("INSTAGRAM_USER_ID", "").strip()
    token = (os.environ.get("INSTAGRAM_ACCESS_TOKEN") or os.environ.get("FB_PAGE_ACCESS_TOKEN") or "").strip()
    video_url = os.environ.get("BULLETIN_VIDEO_URL", "").strip()
    if not ig_user_id or not token:
        print("[SKIP] Instagram credentials not set (INSTAGRAM_USER_ID / INSTAGRAM_ACCESS_TOKEN)")
        return
    if not video_url:
        print(f"[SKIP] Instagram Reel requires a public BULLETIN_VIDEO_URL for {mp4_path}")
        return

    status, data, raw_txt = _http_json(
        "POST",
        f"https://graph.facebook.com/v21.0/{urllib.parse.quote(ig_user_id)}/media",
        body_obj={
            "media_type": "REELS",
            "video_url": video_url,
            "caption": caption[:2200],
            "access_token": token,
        },
        timeout=120,
    )
    if 200 <= status < 300 and data.get("id"):
        print(f"[OK] Instagram Reel container created id={data['id']}")
    else:
        print(f"[WARN] Instagram container status={status}: {raw_txt[:300]}")


def _post_linkedin_video_to_org(
    mp4_path: str,
    org_urn: str,
    page_label: str,
    commentary: str,
    access_token: str,
    api_version: str,
) -> None:
    file_size = os.path.getsize(mp4_path)
    headers = {
        "Authorization": f"Bearer {access_token}",
        "X-Restli-Protocol-Version": "2.0.0",
    }
    if api_version:
        headers["Linkedin-Version"] = api_version

    init_status, init_data, init_raw = _http_json(
        "POST",
        "https://api.linkedin.com/rest/videos?action=initializeUpload",
        headers=headers,
        body_obj={
            "initializeUploadRequest": {
                "owner": org_urn,
                "fileSizeBytes": file_size,
                "uploadCaptions": False,
                "lifespanMinutes": 1440,
            }
        },
        timeout=60,
    )
    val = init_data.get("value") if isinstance(init_data.get("value"), dict) else {}
    upload_url = str(val.get("uploadUrl") or "").strip()
    video_urn = str(val.get("video") or "").strip()

    if not (200 <= init_status < 300 and upload_url and video_urn):
        print(f"[WARN] LinkedIn [{page_label}] initializeUpload failed status={init_status}: {init_raw[:250]}")
        return

    with open(mp4_path, "rb") as f:
        vid_bytes = f.read()

    put_status, _, put_raw = _http_json(
        "PUT",
        upload_url,
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/octet-stream",
        },
        raw_bytes=vid_bytes,
        timeout=180,
    )
    if not (200 <= put_status < 300):
        print(f"[WARN] LinkedIn [{page_label}] video binary upload failed status={put_status}: {put_raw[:250]}")
        return

    fin_headers = dict(headers)
    fin_headers["Content-Type"] = "application/json"
    _http_json(
        "POST",
        "https://api.linkedin.com/rest/videos?action=finalizeUpload",
        headers=fin_headers,
        body_obj={
            "finalizeUploadRequest": {
                "video": video_urn,
                "uploadToken": "",
                "uploadedPartIds": [],
            }
        },
        timeout=60,
    )

    post_status, post_data, post_raw = _http_json(
        "POST",
        "https://api.linkedin.com/rest/posts",
        headers=headers,
        body_obj={
            "author": org_urn,
            "commentary": commentary[:2900],
            "visibility": "PUBLIC",
            "distribution": {
                "feedDistribution": "MAIN_FEED",
                "targetEntities": [],
                "thirdPartyDistributionChannels": [],
            },
            "content": {
                "media": {
                    "title": "Brahmins TV Top 25 News Bulletin",
                    "id": video_urn,
                }
            },
            "lifecycleState": "PUBLISHED",
            "isReshareDisabledByAuthor": False,
        },
        timeout=60,
    )
    if 200 <= post_status < 300:
        print(f"[OK] LinkedIn [{page_label}] ({org_urn}) published post id={post_data.get('id') or 'ok'}")
    else:
        print(f"[WARN] LinkedIn [{page_label}] ({org_urn}) post failed status={post_status}: {post_raw[:250]}")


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
        _post_linkedin_video_to_org(
            mp4_path=mp4_path,
            org_urn=org_urn,
            page_label=page_label,
            commentary=caption,
            access_token=access_token,
            api_version=api_version,
        )


def publish_youtube(mp4_path: str, title: str, description: str) -> None:
    client_id = os.environ.get("YOUTUBE_CLIENT_ID", "").strip()
    client_secret = os.environ.get("YOUTUBE_CLIENT_SECRET", "").strip()
    refresh_token = os.environ.get("YOUTUBE_REFRESH_TOKEN", "").strip()
    playlist_id = os.environ.get("YOUTUBE_PLAYLIST_ID", "").strip()
    if not (client_id and client_secret and refresh_token):
        print("[SKIP] YouTube OAuth credentials not set in environment")
        return

    token_status, token_data, token_raw = _http_json(
        "POST",
        "https://oauth2.googleapis.com/token",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        raw_bytes=urllib.parse.urlencode(
            {
                "client_id": client_id,
                "client_secret": client_secret,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            }
        ).encode("utf-8"),
        timeout=30,
    )
    access_token = str(token_data.get("access_token") or "").strip()
    if not (200 <= token_status < 300 and access_token):
        print(f"[WARN] YouTube token refresh failed status={token_status}: {token_raw[:200]}")
        return

    meta = {
        "snippet": {"title": title[:95], "description": description[:4900], "categoryId": "25"},
        "status": {"privacyStatus": "public", "selfDeclaredMadeForKids": False},
    }
    init_req = urllib.request.Request(
        "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status",
        data=json.dumps(meta).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Type": "video/mp4",
            "X-Upload-Content-Length": str(os.path.getsize(mp4_path)),
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(init_req, timeout=60) as resp:
            upload_session_url = resp.headers.get("Location", "").strip()
    except Exception as e:
        print(f"[WARN] YouTube resumable upload init failed: {e}")
        return

    if not upload_session_url:
        print("[WARN] YouTube upload session URL missing")
        return

    with open(mp4_path, "rb") as f:
        vid_bytes = f.read()

    up_status, up_data, up_raw = _http_json(
        "PUT",
        upload_session_url,
        headers={"Content-Type": "video/mp4", "Content-Length": str(len(vid_bytes))},
        raw_bytes=vid_bytes,
        timeout=240,
    )
    video_id = str(up_data.get("id") or "").strip()
    if 200 <= up_status < 300 and video_id:
        print(f"[OK] YouTube uploaded video id={video_id}")
        if playlist_id:
            _http_json(
                "POST",
                "https://www.googleapis.com/youtube/v3/playlistItems?part=snippet",
                headers={"Authorization": f"Bearer {access_token}"},
                body_obj={
                    "snippet": {
                        "playlistId": playlist_id,
                        "resourceId": {"kind": "youtube#video", "videoId": video_id},
                    }
                },
                timeout=30,
            )
    else:
        print(f"[WARN] YouTube video upload status={up_status}: {up_raw[:250]}")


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
