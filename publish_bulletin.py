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
  2. NO SILENT DROPS OR BREAKING CHANGES: Keep existing Instagram Reels,
     LinkedIn, and YouTube Shorts/Video publishing intact alongside the
     8-page Facebook distribution.
============================================================================
"""

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

SOCIAL_PUBLISH_URL = os.environ.get(
    "SOCIAL_PUBLISH_URL", "https://www.brahminstv.com/api/social-publish"
).strip()
SOCIAL_PUBLISH_SECRET = os.environ.get("SOCIAL_PUBLISH_SECRET", "").strip().strip('"').strip("'")

VIDEO_PATH = os.environ.get("BULLETIN_VIDEO_PATH", "top25-latest.mp4").strip()
VIDEO_URL = os.environ.get("BULLETIN_VIDEO_URL", "").strip()
BULLETIN_META_PATH = os.environ.get("BULLETIN_META_PATH", "top25_current_bulletin.json").strip()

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


def load_bulletin_metadata():
    meta = {}
    if os.path.exists(BULLETIN_META_PATH):
        try:
            with open(BULLETIN_META_PATH, "r", encoding="utf-8") as f:
                meta = json.load(f) or {}
        except Exception as exc:
            print(f"[WARN] Could not parse {BULLETIN_META_PATH}: {exc}")

    now_ist = datetime.now(timezone.utc)
    default_title = f"BTV TOP 25 NEWS SHOTS | {now_ist.strftime('%d %b %Y')}"
    title = (
        os.environ.get("BULLETIN_TITLE", "").strip()
        or str(meta.get("title") or "").strip()
        or default_title
    )
    caption = (
        os.environ.get("BULLETIN_CAPTION", "").strip()
        or str(meta.get("caption") or meta.get("description") or "").strip()
        or f"{title}\n\nWatch the latest top news updates on Brahmins TV.\n#BrahminsTV #BreakingNews #Top25News #NewsShots"
    )
    video_url = VIDEO_URL or str(meta.get("videoUrl") or meta.get("video_url") or "").strip()
    news_id = str(meta.get("newsId") or meta.get("id") or f"BTV-BULLETIN-{int(time.time())}").strip()
    article_url = str(meta.get("url") or "https://www.brahminstv.com").strip()

    return {
        "newsId": news_id,
        "title": title,
        "caption": caption,
        "videoUrl": video_url,
        "url": article_url,
    }


def http_post_json(url, payload, headers=None, timeout=90):
    req_headers = {"Content-Type": "application/json", "User-Agent": "BrahminsTV-Bulletin-Publisher/2.0"}
    if headers:
        req_headers.update(headers)
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=req_headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as err:
        body = err.read().decode("utf-8", errors="replace")
        return err.code, body
    except Exception as exc:
        return 0, str(exc)


def publish_facebook_via_bridge(meta):
    """
    Posts the bulletin video to all 8 Facebook pages through the unified
    Cloudflare /api/social-publish endpoint using SOCIAL_PUBLISH_SECRET.
    """
    if not SOCIAL_PUBLISH_SECRET:
        print("[WARN] SOCIAL_PUBLISH_SECRET not set; checking direct FB secrets fallback.")
        return False

    if not meta["videoUrl"]:
        print("[ERR] BULLETIN_VIDEO_URL is empty; upload video to GitHub Release/R2 before publishing.")
        return False

    ts_ms = int(time.time() * 1000)
    page_posts = []
    for idx, page in enumerate(DEFAULT_FB_PAGES):
        page_posts.append({
            "index": idx,
            "pageId": page["id"],
            "pageName": page["name"],
            "text_id": meta["newsId"],
            "message": meta["caption"],
            "videoUrl": meta["videoUrl"],
            "mediaType": "video",
            "article": {
                "newsId": meta["newsId"],
                "title": meta["title"],
                "summary": meta["caption"][:500],
                "url": meta["url"],
                "videoUrl": meta["videoUrl"],
            },
        })

    payload = {
        "idempotency_key": f"btv_bulletin_fb_{meta['newsId']}_{ts_ms}",
        "text_id": meta["newsId"],
        "mode": "btv_bulletin_video_8pages",
        "mediaType": "video",
        "message": meta["caption"],
        "actor": "brahminstv",
        "videoUrl": meta["videoUrl"],
        "article": {
            "newsId": meta["newsId"],
            "title": meta["title"],
            "summary": meta["caption"][:500],
            "url": meta["url"],
            "videoUrl": meta["videoUrl"],
        },
        "pagePosts": page_posts,
        "platforms": ["facebook"],
    }

    headers = {
        "x-social-publisher-secret": SOCIAL_PUBLISH_SECRET,
        "x-actor": "brahminstv",
    }

    print(f"[FB] Posting bulletin video to 8 Facebook pages via {SOCIAL_PUBLISH_URL} ...")
    status, body = http_post_json(SOCIAL_PUBLISH_URL, payload, headers=headers, timeout=120)
    print(f"[FB] Bridge HTTP {status}: {body}")

    if 200 <= status < 300:
        try:
            parsed = json.loads(body or "{}")
            if parsed.get("fb_post_id") or parsed.get("fb_extra_posts") or parsed.get("ok"):
                print("[FB] Successfully routed bulletin video to Facebook pages.")
                return True
        except Exception:
            pass
    return False


def publish_facebook_direct_fallback(meta):
    """
    Fallback direct Graph API video upload if FB_EXTRA_PAGES_JSON or FB_PAGE_ID
    is explicitly provided in GitHub Secrets.
    """
    pages = []
    raw_extra = os.environ.get("FB_EXTRA_PAGES_JSON", "").strip()
    if raw_extra:
        try:
            loaded = json.loads(raw_extra)
            if isinstance(loaded, dict) and isinstance(loaded.get("data"), list):
                loaded = loaded["data"]
            if isinstance(loaded, list):
                for item in loaded:
                    pid = str(item.get("id") or item.get("page_id") or "").strip()
                    tok = str(item.get("access_token") or item.get("token") or "").strip()
                    name = str(item.get("name") or pid).strip()
                    if pid and tok:
                        pages.append({"id": pid, "name": name, "access_token": tok})
        except Exception as exc:
            print(f"[ERR] Invalid FB_EXTRA_PAGES_JSON: {exc}")

    primary_id = os.environ.get("FB_PAGE_ID", "").strip()
    primary_tok = os.environ.get("FB_PAGE_ACCESS_TOKEN", "").strip()
    if primary_id and primary_tok and not any(p["id"] == primary_id for p in pages):
        pages.insert(0, {"id": primary_id, "name": "Brahmins TV", "access_token": primary_tok})

    if not pages:
        print("[SKIP] No valid Facebook page tokens found in SOCIAL_PUBLISH_SECRET bridge or FB_EXTRA_PAGES_JSON / FB_PAGE_ID.")
        return False

    if not meta["videoUrl"]:
        print("[ERR] Missing BULLETIN_VIDEO_URL for direct Graph API fallback.")
        return False

    any_ok = False
    for page in pages:
        graph_url = f"https://graph-video.facebook.com/v21.0/{page['id']}/videos"
        form = urllib.parse.urlencode({
            "file_url": meta["videoUrl"],
            "description": meta["caption"],
            "title": meta["title"],
            "access_token": page["access_token"],
        }).encode("utf-8")
        req = urllib.request.Request(graph_url, data=form, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                res_body = resp.read().decode("utf-8", errors="replace")
                print(f"[FB-DIRECT] {page['name']} ({page['id']}) -> HTTP {resp.status}: {res_body}")
                any_ok = True
        except urllib.error.HTTPError as err:
            err_body = err.read().decode("utf-8", errors="replace")
            print(f"[ERR] {page['name']} ({page['id']}) -> HTTP {err.code}: {err_body}")
        except Exception as exc:
            print(f"[ERR] {page['name']} ({page['id']}) -> {exc}")
        time.sleep(2)
    return any_ok


def publish_instagram_via_bridge_or_graph(meta):
    ig_user_id = os.environ.get("INSTAGRAM_BUSINESS_ID", "").strip() or os.environ.get("IG_USER_ID", "").strip()
    ig_token = os.environ.get("INSTAGRAM_ACCESS_TOKEN", "").strip() or os.environ.get("IG_ACCESS_TOKEN", "").strip()
    if not ig_user_id or not ig_token or not meta["videoUrl"]:
        print("[SKIP] Instagram credentials or videoUrl not configured.")
        return False

    create_url = f"https://graph.facebook.com/v21.0/{ig_user_id}/media"
    form = urllib.parse.urlencode({
        "media_type": "REELS",
        "video_url": meta["videoUrl"],
        "caption": meta["caption"],
        "share_to_feed": "true",
        "access_token": ig_token,
    }).encode("utf-8")
    req = urllib.request.Request(create_url, data=form, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        print(f"[ERR] Instagram container creation failed: {exc}")
        return False

    creation_id = data.get("id")
    if not creation_id:
        print(f"[ERR] Instagram did not return container ID: {data}")
        return False

    for _ in range(18):
        time.sleep(10)
        status_url = (
            f"https://graph.facebook.com/v21.0/{creation_id}"
            f"?fields=status_code&access_token={urllib.parse.quote(ig_token)}"
        )
        try:
            with urllib.request.urlopen(status_url, timeout=30) as resp:
                st = json.loads(resp.read().decode("utf-8")).get("status_code")
            print(f"[IG] Container {creation_id} status: {st}")
            if st == "FINISHED":
                break
            if st == "ERROR":
                return False
        except Exception as exc:
            print(f"[WARN] IG status poll error: {exc}")

    pub_url = f"https://graph.facebook.com/v21.0/{ig_user_id}/media_publish"
    pub_form = urllib.parse.urlencode({
        "creation_id": creation_id,
        "access_token": ig_token,
    }).encode("utf-8")
    pub_req = urllib.request.Request(pub_url, data=pub_form, method="POST")
    try:
        with urllib.request.urlopen(pub_req, timeout=60) as resp:
            pub_body = resp.read().decode("utf-8", errors="replace")
            print(f"[IG] Published Reel: {pub_body}")
            return True
    except Exception as exc:
        print(f"[ERR] Instagram publish failed: {exc}")
        return False


def main():
    meta = load_bulletin_metadata()
    print(f"[INFO] Publishing bulletin: {meta['title']}")
    print(f"[INFO] Video URL: {meta['videoUrl'] or '(none)'}")

    fb_ok = publish_facebook_via_bridge(meta)
    if not fb_ok:
        fb_ok = publish_facebook_direct_fallback(meta)

    ig_ok = publish_instagram_via_bridge_or_graph(meta)

    print(f"[DONE] Summary -> Facebook: {fb_ok} | Instagram: {ig_ok}")
    if not fb_ok and not ig_ok:
        sys.exit(1)


if __name__ == "__main__":
    main()
