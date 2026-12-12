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
