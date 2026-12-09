#!/usr/bin/env python3
# CodeRule: Triggers for this workflow are dispatched externally from Google Apps Script
# (do not add or rely on GitHub Actions cron schedules). Keep card/feed loading fallbacks,
# 36-hour deduplication tracking, and multi-platform publishing entry points intact; match
# the exact env variable names in bulletin.yml (FB_EXTRA_PAGES_JSON, INSTAGRAM_USER_ID,
# INSTAGRAM_ACCESS_TOKEN, RELEASE_TAG, GITHUB_REPOSITORY, LINKEDIN_ACCESS_TOKEN,
# LINKEDIN_VERSION, BGP_Main_Company_Id, Unite_Hindus_Company_Id, DJP_Main_Company_Id,
# YOUTUBE_*), keep LinkedIn video bulletins strictly on Brahmins TV page alone
# (never on Deva's personal ID or reshare orgs), and handle LinkedIn 200 initializeUpload
# responses cleanly even when log masking alters raw JSON text.
"""
Brahmins TV - Top 25 News Bulletin Publisher
Connects to the existing bulletin.yml environment variables and GitHub Release
asset URL, publishing top25-latest.mp4 to Facebook (FB_EXTRA_PAGES_JSON),
Instagram Reels, LinkedIn (Brahmins TV page alone), and YouTube.
"""

import datetime as dt
import hashlib
import json
import mimetypes
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any, Dict, List, Optional, Set, Tuple

BULLETIN_CARDS_JSON_PATH = os.environ.get("BULLETIN_CARDS_JSON_PATH", "top25_current_bulletin.json")
OUTPUT_MP4_PATH = os.environ.get("OUTPUT_MP4_PATH", "top25-latest.mp4")
USED_BULLETINS_FILE = (
    os.environ.get("USED_JSON_PATH", "").strip()
    or os.environ.get("USED_BULLETINS_FILE", "used_bulletins.json")
)
DEDUP_LOOKBACK_HOURS = 36
DEFAULT_BRAHMINS_TV_ORG_URN = "urn:li:organization:143771928"
LINKEDIN_FALLBACK_CHUNK_BYTES = 4 * 1024 * 1024  # 4 MB chunks if single PUT returns 413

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


def _is_approved_video_bulletin_hour() -> bool:
    allow_any = os.environ.get("ALLOW_NON_7AM_7PM_BULLETIN", "").strip().lower() in ("1", "true", "yes")
    if allow_any:
        return True
    now_ist = _get_ist_now()
    # Strictly 7:00 AM (hour 7) and 7:00 PM (hour 19) IST windows
    return now_ist.hour in (7, 19)


def _resolve_time_window() -> Tuple[int, int, str]:
    now_h = _get_ist_now().hour
    if now_h < 12:
        return 7, 12, "7 AM Bulletin"
    return 19, 24, "7 PM Bulletin"


def _clean_text(val: Any) -> str:
    s = str(val or "")
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _story_fingerprint(title: str) -> str:
    norm = re.sub(r"[^a-z0-9]+", " ", _clean_text(title).lower()).strip()
    return hashlib.sha1(norm.encode("utf-8")).hexdigest()[:16]


def _env_ci(*names: str) -> str:
    """Case-insensitive environment lookup so mixed-case and upper-case secrets both resolve."""
    lower_map = {k.lower(): v for k, v in os.environ.items()}
    for name in names:
        direct = os.environ.get(name, "").strip()
        if direct:
            return direct
        ci = lower_map.get(name.lower(), "").strip()
        if ci:
            return ci
    return ""


def _normalize_org_urn(raw_val: str) -> str:
    val = _clean_text(raw_val)
    if not val:
        return ""
    if val.startswith("urn:li:organization:"):
        return val
    digits = re.sub(r"\D+", "", val)
    return f"urn:li:organization:{digits}" if digits else ""


def _get_public_release_video_url() -> str:
    explicit = os.environ.get("BULLETIN_VIDEO_URL", "").strip()
    if explicit:
        return explicit
    repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    tag = os.environ.get("RELEASE_TAG", "latest-bulletin").strip()
    mp4_name = os.path.basename(OUTPUT_MP4_PATH)
    if repo and tag and mp4_name:
        return f"https://github.com/{repo}/releases/download/{tag}/{urllib.parse.quote(mp4_name)}"
    return ""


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


def _http_raw_with_headers(
    method: str,
    url: str,
    headers: Optional[Dict[str, str]] = None,
    raw_bytes: Optional[bytes] = None,
    timeout: int = 180,
) -> Tuple[int, Dict[str, str], str]:
    hdrs = dict(headers or {})
    req = urllib.request.Request(url, data=raw_bytes, headers=hdrs, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = resp.getcode() or 200
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            txt = resp.read().decode("utf-8", errors="replace")
            return status, resp_headers, txt
    except urllib.error.HTTPError as e:
        status = e.code
        resp_headers = {k.lower(): v for k, v in e.headers.items()} if e.headers else {}
        txt = e.read().decode("utf-8", errors="replace") if e.fp else str(e)
        return status, resp_headers, txt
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
    lead_title = _clean_text(items[0]["title"]) if items else slot_label
    lines = [f"{ist_str} | BTV TOP 25 NEWS SHOTS | {lead_title}", ""]
    for idx, it in enumerate(items[:25], start=1):
        lines.append(f"{idx:02d}. {it['title']}")
    lines.extend(["", "#BrahminsTV #Top25NewsShots #NewsBulletin #IndiaNews"])
    return "\n".join(lines)


def _looks_like_fb_token(tok: str) -> bool:
    t = _clean_text(tok).strip('"').strip("'")
    if len(t) < 20 or " " in t:
        return False
    return re.fullmatch(r"[A-Za-z0-9._|-]+", t) is not None


def _parse_fb_pages() -> List[Dict[str, str]]:
    pages: List[Dict[str, str]] = []
    seen_ids: Set[str] = set()
    ignored_keys = {"data", "paging", "error", "summary", "meta"}

    raw_json = _env_ci("FB_EXTRA_PAGES_JSON", "FACEBOOK_EXTRA_PAGES_JSON")
    if raw_json:
        try:
            parsed = json.loads(raw_json)
            entries: List[Dict[str, str]] = []
            if isinstance(parsed, dict):
                if "pages" in parsed and isinstance(parsed["pages"], list):
                    for item in parsed["pages"]:
                        if isinstance(item, dict):
                            pid = _clean_text(item.get("page_id") or item.get("id") or item.get("pageId") or "")
                            tok = _clean_text(
                                item.get("access_token") or item.get("token") or item.get("page_token") or item.get("pageToken") or ""
                            ).strip('"').strip("'")
                            name = _clean_text(item.get("name") or item.get("page_name") or pid)
                            entries.append({"page_id": pid, "access_token": tok, "name": name})
                else:
                    for k, v in parsed.items():
                        k_clean = _clean_text(k)
                        if k_clean.lower() in ignored_keys:
                            continue
                        if isinstance(v, dict):
                            pid = _clean_text(v.get("page_id") or v.get("id") or v.get("pageId") or k_clean)
                            tok = _clean_text(
                                v.get("access_token") or v.get("token") or v.get("page_token") or v.get("pageToken") or ""
                            ).strip('"').strip("'")
                            name = _clean_text(v.get("name") or v.get("page_name") or k_clean)
                            entries.append({"page_id": pid, "access_token": tok, "name": name})
                        elif isinstance(v, str):
                            entries.append({
                                "page_id": k_clean,
                                "access_token": _clean_text(v).strip('"').strip("'"),
                                "name": k_clean,
                            })
            elif isinstance(parsed, list):
                for item in parsed:
                    if isinstance(item, dict):
                        pid = _clean_text(item.get("page_id") or item.get("id") or item.get("pageId") or "")
                        tok = _clean_text(
                            item.get("access_token") or item.get("token") or item.get("page_token") or item.get("pageToken") or ""
                        ).strip('"').strip("'")
                        name = _clean_text(item.get("name") or item.get("page_name") or pid)
                        entries.append({"page_id": pid, "access_token": tok, "name": name})

            for entry in entries:
                pid = entry.get("page_id", "")
                tok = entry.get("access_token", "")
                pname = entry.get("name", pid)
                if not pid or pid.lower() in ignored_keys:
                    continue
                if not _looks_like_fb_token(tok):
                    print(f"[WARN] Facebook page [{pname}] ({pid}) skipped: invalid or short token")
                    continue
                if pid not in seen_ids:
                    seen_ids.add(pid)
                    pages.append({"page_id": pid, "access_token": tok, "name": pname})
        except Exception as e:
            print(f"[WARN] Could not parse FB_EXTRA_PAGES_JSON: {e}")

    single_id = _env_ci("FB_PAGE_ID", "FACEBOOK_PAGE_ID")
    single_tok = _env_ci("FB_PAGE_ACCESS_TOKEN", "FACEBOOK_PAGE_ACCESS_TOKEN", "FB_PAGE_TOKEN", "META_PAGE_TOKEN").strip('"').strip("'")
    if single_id and _looks_like_fb_token(single_tok) and single_id not in seen_ids:
        pages.insert(0, {"page_id": single_id, "access_token": single_tok, "name": "Brahmins TV"})

    return pages


def publish_facebook(mp4_path: str, caption: str) -> None:
    pages = _parse_fb_pages()
    if not pages:
        print("[SKIP] No valid Facebook page tokens found in FB_EXTRA_PAGES_JSON or FB_PAGE_ID")
        return

    for idx, pg in enumerate(pages):
        if idx > 0:
            time.sleep(2)
        pid = pg["page_id"]
        tok = pg["access_token"]
        pname = pg["name"]
        body, ctype = _encode_multipart(
            {"access_token": tok, "description": caption, "title": "BTV Top 25 News Shots"},
            "source",
            mp4_path,
        )
        status, data, raw_txt = _http_json(
            "POST",
            f"https://graph-video.facebook.com/v21.0/{urllib.parse.quote(pid)}/videos",
            headers={"Content-Type": ctype},
            raw_bytes=body,
            timeout=240,
        )
        if 200 <= status < 300:
            print(f"[OK] Facebook [{pname}] published video id={data.get('id') or data.get('video_id') or 'ok'}")
        else:
            print(f"[WARN] Facebook [{pname}] upload status={status}: {raw_txt[:260]}")


def publish_instagram(mp4_path: str, caption: str) -> None:
    ig_user_id = _env_ci("INSTAGRAM_USER_ID", "INSTAGRAM_BUSINESS_ACCOUNT_ID", "IG_USER_ID")
    token = _env_ci("INSTAGRAM_ACCESS_TOKEN", "IG_ACCESS_TOKEN", "FB_PAGE_ACCESS_TOKEN", "FACEBOOK_PAGE_ACCESS_TOKEN")
    video_url = _get_public_release_video_url()
    if not ig_user_id or not token:
        print("[SKIP] Instagram credentials not set (INSTAGRAM_USER_ID / INSTAGRAM_ACCESS_TOKEN)")
        return
    if not video_url:
        print(f"[SKIP] Public video URL unavailable for Instagram Reel ({mp4_path})")
        return

    c_status, c_data, c_raw = _http_json(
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
    creation_id = str(c_data.get("id") or "").strip()
    if not (200 <= c_status < 300 and creation_id):
        print(f"[WARN] Instagram Reel container failed status={c_status}: {c_raw[:260]}")
        return

    for _ in range(18):
        time.sleep(5)
        s_code, s_data, _ = _http_json(
            "GET",
            f"https://graph.facebook.com/v21.0/{urllib.parse.quote(creation_id)}"
            f"?fields=status_code&access_token={urllib.parse.quote(token)}",
            timeout=30,
        )
        st = str(s_data.get("status_code") or "").upper()
        if st == "FINISHED":
            break
        if st in ("ERROR", "EXPIRED") or s_code >= 400:
            print(f"[WARN] Instagram Reel processing failed status={st}")
            return

    p_status, p_data, p_raw = _http_json(
        "POST",
        f"https://graph.facebook.com/v21.0/{urllib.parse.quote(ig_user_id)}/media_publish",
        body_obj={"creation_id": creation_id, "access_token": token},
        timeout=60,
    )
    if 200 <= p_status < 300:
        print(f"[OK] Instagram Reel published id={p_data.get('id') or creation_id}")
    else:
        print(f"[WARN] Instagram Reel publish status={p_status}: {p_raw[:260]}")


def get_brahminstv_linkedin_target() -> Tuple[str, str]:
    """
    News video bulletins on LinkedIn are published strictly to the Brahmins TV
    organization page alone (never Deva's personal ID or reshare orgs).
    """
    raw_urn = _env_ci("LINKEDIN_ORG_URN_BRAHMINS_TV", "LINKEDIN_ORG_URN") or DEFAULT_BRAHMINS_TV_ORG_URN
    return "brahminstv page", _normalize_org_urn(raw_urn)


def get_allowed_linkedin_pages() -> List[Tuple[str, str]]:
    """
    Approved LinkedIn organization targets helper retained for compatibility
    (BGP_Main_Company_Id, DJP_Main_Company_Id, Unite_Hindus_Company_Id).
    """
    candidates = [
        ("bgp main", _normalize_org_urn(_env_ci("BGP_Main_Company_Id", "BGP_MAIN_COMPANY_ID"))),
        ("djp main", _normalize_org_urn(_env_ci("DJP_Main_Company_Id", "DJP_MAIN_COMPANY_ID"))),
        ("unite hindus", _normalize_org_urn(_env_ci("Unite_Hindus_Company_Id", "UNITE_HINDUS_COMPANY_ID"))),
    ]
    seen_urns: Set[str] = set()
    approved: List[Tuple[str, str]] = []
    for label, urn in candidates:
        if urn and urn not in seen_urns:
            seen_urns.add(urn)
            approved.append((label, urn))
    return approved


def _extract_linkedin_upload_plan(
    init_data: Dict[str, Any], init_raw: str
) -> Tuple[List[Dict[str, Any]], str, str]:
    """
    Extracts LinkedIn's multi-part uploadInstructions list (uploadUrl, firstByte,
    lastByte), video URN, and optional uploadToken from initializeUpload.
    """
    val = init_data.get("value") if isinstance(init_data.get("value"), dict) else init_data
    video_urn = str(val.get("video") or init_data.get("video") or "").strip()
    upload_token = str(val.get("uploadToken") or init_data.get("uploadToken") or "").strip()
    raw_instructions = val.get("uploadInstructions") if isinstance(val.get("uploadInstructions"), list) else []

    instructions: List[Dict[str, Any]] = []
    for inst in raw_instructions:
        if not isinstance(inst, dict):
            continue
        u_url = str(inst.get("uploadUrl") or "").strip()
        if not u_url:
            continue
        first_b = inst.get("firstByte")
        last_b = inst.get("lastByte")
        instructions.append({
            "uploadUrl": u_url,
            "firstByte": int(first_b) if first_b is not None else None,
            "lastByte": int(last_b) if last_b is not None else None,
        })

    if not instructions:
        single_url = str(val.get("uploadUrl") or init_data.get("uploadUrl") or "").strip()
        if not single_url and init_raw:
            m_url = re.search(r'uploadUrl"\s*:\s*"([^"]+)"', init_raw)
            if m_url:
                single_url = m_url.group(1)
        if single_url:
            instructions.append({"uploadUrl": single_url, "firstByte": None, "lastByte": None})

    if not video_urn and init_raw:
        m_vid = re.search(r"(urn:li:video:[A-Za-z0-9_-]+)", init_raw)
        if m_vid:
            video_urn = m_vid.group(1)

    return instructions, video_urn, upload_token


def _upload_linkedin_multipart_instructions(
    instructions: List[Dict[str, Any]],
    vid_bytes: bytes,
    access_token: str,
    page_label: str,
) -> Tuple[bool, List[str]]:
    """
    Follows LinkedIn's exact uploadInstructions byte-range slices (supporting large
    10+ minute videos cleanly) and returns the collected ETag uploadedPartIds.
    """
    total_len = len(vid_bytes)
    part_etags: List[str] = []

    for part_idx, inst in enumerate(instructions):
        u_url = inst["uploadUrl"]
        first_b = inst["firstByte"]
        last_b = inst["lastByte"]

        if first_b is not None and last_b is not None and last_b >= first_b:
            slice_bytes = vid_bytes[first_b : last_b + 1]
            req_headers = {
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/octet-stream",
            }
            status, resp_hdrs, raw_txt = _http_raw_with_headers(
                "PUT",
                u_url,
                headers=req_headers,
                raw_bytes=slice_bytes,
                timeout=240,
            )
            if not (200 <= status < 300):
                print(
                    f"[WARN] LinkedIn [{page_label}] part {part_idx + 1}/{len(instructions)} "
                    f"({first_b}-{last_b}) failed status={status}: {raw_txt[:220]}"
                )
                return False, []
            etag = str(resp_hdrs.get("etag") or "").strip().strip('"')
            if etag:
                part_etags.append(etag)
        else:
            # Single-instruction response: try full PUT first, then chunked Content-Range on 413
            status, resp_hdrs, raw_txt = _http_raw_with_headers(
                "PUT",
                u_url,
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Content-Type": "application/octet-stream",
                },
                raw_bytes=vid_bytes,
                timeout=240,
            )
            if 200 <= status < 300:
                etag = str(resp_hdrs.get("etag") or "").strip().strip('"')
                if etag:
                    part_etags.append(etag)
                return True, part_etags

            if status != 413:
                print(f"[WARN] LinkedIn [{page_label}] video upload failed status={status}: {raw_txt[:250]}")
                return False, []

            print(f"[INFO] LinkedIn [{page_label}] single PUT returned 413 ({total_len} bytes); retrying in chunks")
            for offset in range(0, total_len, LINKEDIN_FALLBACK_CHUNK_BYTES):
                chunk = vid_bytes[offset : offset + LINKEDIN_FALLBACK_CHUNK_BYTES]
                end_byte = offset + len(chunk) - 1
                c_status, c_hdrs, c_raw = _http_raw_with_headers(
                    "PUT",
                    u_url,
                    headers={
                        "Authorization": f"Bearer {access_token}",
                        "Content-Type": "application/octet-stream",
                        "Content-Range": f"bytes {offset}-{end_byte}/{total_len}",
                    },
                    raw_bytes=chunk,
                    timeout=240,
                )
                if not (200 <= c_status < 300):
                    print(
                        f"[WARN] LinkedIn [{page_label}] chunk {offset}-{end_byte} failed "
                        f"status={c_status}: {c_raw[:220]}"
                    )
                    return False, []
                c_etag = str(c_hdrs.get("etag") or "").strip().strip('"')
                if c_etag:
                    part_etags.append(c_etag)

    return True, part_etags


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
                "uploadThumbnail": False,
            }
        },
        timeout=60,
    )
    instructions, video_urn, upload_token = _extract_linkedin_upload_plan(init_data, init_raw)

    if not (200 <= init_status < 300 and instructions and video_urn):
        print(f"[WARN] LinkedIn [{page_label}] initializeUpload failed status={init_status}: {init_raw[:250]}")
        return

    with open(mp4_path, "rb") as f:
        vid_bytes = f.read()

    ok_upload, part_etags = _upload_linkedin_multipart_instructions(
        instructions=instructions,
        vid_bytes=vid_bytes,
        access_token=access_token,
        page_label=page_label,
    )
    if not ok_upload:
        return

    fin_headers = dict(headers)
    fin_headers["Content-Type"] = "application/json"
    fin_status, _, fin_raw = _http_json(
        "POST",
        "https://api.linkedin.com/rest/videos?action=finalizeUpload",
        headers=fin_headers,
        body_obj={
            "finalizeUploadRequest": {
                "video": video_urn,
                "uploadToken": upload_token,
                "uploadedPartIds": part_etags,
            }
        },
        timeout=60,
    )
    if not (200 <= fin_status < 300):
        print(f"[WARN] LinkedIn [{page_label}] finalizeUpload status={fin_status}: {fin_raw[:250]}")
        return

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
                    "title": "BTV Top 25 News Shots",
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
    access_token = _env_ci("LINKEDIN_ACCESS_TOKEN")
    page_label, org_urn = get_brahminstv_linkedin_target()
    api_version = _env_ci("LINKEDIN_VERSION")
    if not access_token:
        print("[SKIP] LinkedIn access token not set (LINKEDIN_ACCESS_TOKEN)")
        return
    if not org_urn:
        print("[SKIP] Brahmins TV LinkedIn organization URN not resolved")
        return

    _post_linkedin_video_to_org(
        mp4_path=mp4_path,
        org_urn=org_urn,
        page_label=page_label,
        commentary=caption,
        access_token=access_token,
        api_version=api_version,
    )


def publish_youtube(mp4_path: str, title: str, description: str) -> None:
    client_id = _env_ci("YOUTUBE_CLIENT_ID")
    client_secret = _env_ci("YOUTUBE_CLIENT_SECRET")
    refresh_token = _env_ci("YOUTUBE_REFRESH_TOKEN")
    playlist_id = _env_ci("YOUTUBE_PLAYLIST_ID")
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
    if not _is_approved_video_bulletin_hour():
        ist_now = _get_ist_now().strftime("%d %b %Y, %I:%M %p IST")
        print(f"[SKIP] News video bulletin only runs at 7:00 AM and 7:00 PM IST (current: {ist_now}).")
        return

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

    if not os.path.exists(OUTPUT_MP4_PATH) or os.path.getsize(OUTPUT_MP4_PATH) <= 0:
        raise FileNotFoundError(f"Missing or empty built video file: {OUTPUT_MP4_PATH}")

    caption = build_bulletin_caption(pool, slot_label)
    ist_date = _get_ist_now().strftime("%d %b %Y, %I:%M %p IST")
    lead_title = _clean_text(pool[0]["title"])[:65]
    yt_title = f"{ist_date} | BTV TOP 25 NEWS SHOTS | {lead_title}"[:95]

    publish_facebook(OUTPUT_MP4_PATH, caption)
    publish_instagram(OUTPUT_MP4_PATH, caption)
    publish_linkedin(OUTPUT_MP4_PATH, caption)
    publish_youtube(OUTPUT_MP4_PATH, yt_title, caption)

    save_used_fingerprints(pool, prior_entries)
    print(f"[SUCCESS] Completed publish run for {OUTPUT_MP4_PATH} ({len(pool)} items)")


if __name__ == "__main__":
    main()
