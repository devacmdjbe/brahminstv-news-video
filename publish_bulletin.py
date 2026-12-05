import datetime
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

GRAPH_VERSION = "v27.0"
MP4_PATH = os.getenv("OUTPUT_MP4_PATH", "top25-latest.mp4")
USED_JSON_PATH = os.getenv("USED_JSON_PATH", "used_bulletins.json")
BULLETIN_CARDS_JSON_PATH = os.getenv("BULLETIN_CARDS_JSON_PATH", "top25_current_bulletin.json")
GITHUB_REPOSITORY = os.getenv("GITHUB_REPOSITORY", "")
RELEASE_TAG = os.getenv("RELEASE_TAG", "latest-bulletin")

BTV_VOICE_ROTATION = [
    {"slot": "F1", "gender": "female", "voice": "en-IN-NeerjaNeural", "rate": "+2%", "pitch": "+0Hz"},
    {"slot": "M1", "gender": "male", "voice": "en-IN-PrabhatNeural", "rate": "+0%", "pitch": "+0Hz"},
    {"slot": "F2", "gender": "female", "voice": "en-IN-NeerjaExpressiveNeural", "rate": "+4%", "pitch": "+1Hz"},
    {"slot": "M2", "gender": "male", "voice": "en-IN-AaravNeural", "rate": "+1%", "pitch": "-1Hz"},
    {"slot": "F3", "gender": "female", "voice": "en-IN-KavyaNeural", "rate": "+2%", "pitch": "+1Hz"},
]


def pick_voice_for_slide(slide_index: int, story: dict | None = None) -> dict:
    if not BTV_VOICE_ROTATION:
        raise ValueError("BTV_VOICE_ROTATION must not be empty")
    return BTV_VOICE_ROTATION[slide_index % len(BTV_VOICE_ROTATION)]


def ist_slot_info():
    ist_now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=5, minutes=30)))
    hr = ist_now.hour
    date_str = ist_now.strftime("%d %b %Y")
    if hr < 10:
        short_slot = "7 AM"
        long_slot = "7 AM Morning"
    elif hr < 15:
        short_slot = "12 PM"
        long_slot = "12 PM Afternoon"
    elif hr < 20:
        short_slot = "5 PM"
        long_slot = "5 PM Evening"
    else:
        short_slot = "10 PM"
        long_slot = "10 PM Night"
    return {
        "date_str": date_str,
        "short_slot": short_slot,
        "long_slot": long_slot,
        "full_label": f"{long_slot} Bulletin ({date_str})",
    }


def ist_slot_label():
    return ist_slot_info()["full_label"]


def _trim_at_word_boundary(text: str, max_len: int) -> str:
    clean = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(clean) <= max_len:
        return clean
    if max_len <= 4:
        return clean[:max_len].strip()
    cut = clean[: max_len - 3]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    cut = cut.rstrip(" ,;:-|•/—")
    return f"{cut}..." if cut else clean[:max_len].strip()


def _sanitize_headline(title):
    t = re.sub(r"\s+", " ", str(title or "")).strip()
    if not t:
        return ""
    t = re.sub(
        r"\b(?:West Bengal\s+)?(?:Chief Minister|CM)\s+Mamata Banerjee\b",
        "Former West Bengal CM Mamata Banerjee",
        t,
        flags=re.IGNORECASE,
    )
    t = re.sub(
        r"\bMamata Banerjee\s*,?\s*(?:the\s+)?(?:sitting\s+|current\s+)?(?:West Bengal\s+)?(?:Chief Minister|CM)\b",
        "Mamata Banerjee, Former West Bengal CM",
        t,
        flags=re.IGNORECASE,
    )
    return t


def _headline_key(title):
    cleaned = re.sub(r"[^a-z0-9\s]", " ", title.lower())
    cleaned = re.sub(r"\bthirteen\b", "13", cleaned)
    tokens = [w for w in cleaned.split() if len(w) >= 3]
    return " ".join(sorted(set(tokens))[:8])


def _parse_titles_from_json_data(data, limit=25, deduplicate=True):
    items = []
    if isinstance(data, list):
        items = data
    elif isinstance(data, dict):
        for key in ("cards", "flash_news", "top25", "latest", "stories", "items", "articles", "used", "bulletins"):
            if isinstance(data.get(key), list):
                items = data[key]
                break
        if not items:
            vals = list(data.values())
            if vals and isinstance(vals[-1], dict) and isinstance(vals[-1].get("stories"), list):
                items = vals[-1]["stories"]
            else:
                items = [v for v in vals if isinstance(v, dict)]

    titles = []
    seen_keys = set()
    for entry in items:
        if isinstance(entry, str):
            raw_t = entry
        elif isinstance(entry, dict):
            raw_t = (
                entry.get("title")
                or entry.get("headline")
                or entry.get("card_title")
                or entry.get("flash_headline")
                or ""
            )
        else:
            raw_t = ""
        t = _sanitize_headline(raw_t)
        if not t or t in titles:
            continue
        if deduplicate:
            h_key = _headline_key(t)
            if h_key and h_key in seen_keys:
                continue
            if h_key:
                seen_keys.add(h_key)
        titles.append(t)
        if len(titles) >= limit:
            break
    return titles


def extract_aired_headlines():
    # Primary source: exact 25 flash news cards / stories rendered into the current bulletin video.
    if BULLETIN_CARDS_JSON_PATH and os.path.exists(BULLETIN_CARDS_JSON_PATH):
        try:
            with open(BULLETIN_CARDS_JSON_PATH, "r", encoding="utf-8") as f:
                card_data = json.load(f)
            card_titles = _parse_titles_from_json_data(card_data, limit=25, deduplicate=False)
            if card_titles:
                print(f"Using {len(card_titles)} headlines from {BULLETIN_CARDS_JSON_PATH}")
                return card_titles[:25]
        except Exception as exc:
            print(f"Warning: could not parse {BULLETIN_CARDS_JSON_PATH}: {exc}")

    # Fallback source if BULLETIN_CARDS_JSON_PATH is not yet generated.
    if not os.path.exists(USED_JSON_PATH):
        return []
    try:
        with open(USED_JSON_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as exc:
        print(f"Warning: could not parse {USED_JSON_PATH}: {exc}")
        return []

    print(f"Falling back to headlines from {USED_JSON_PATH}")
    return _parse_titles_from_json_data(data, limit=25, deduplicate=True)


def build_viral_copy():
    slot_meta = ist_slot_info()
    slot = slot_meta["full_label"]
    headlines = extract_aired_headlines()

    lead = headlines[0] if len(headlines) >= 1 else "Top National, Tamil Nadu & Global Headlines"
    second = headlines[1] if len(headlines) >= 2 else ""
    third = headlines[2] if len(headlines) >= 3 else ""

    prefix = f"BTV TOP 25 NEWS SHOTS | {slot_meta['date_str']}, {slot_meta['short_slot']}"
    viral_title = _trim_at_word_boundary(f"{prefix} | {lead}", 98)

    if len(headlines) >= 3:
        lead_para = (
            f"WATCH {prefix}: {lead}, {second}, and {third} headline "
            f"Brahmins TV's fast-paced {slot} roundup."
        )
    elif second:
        lead_para = (
            f"WATCH {prefix}: {lead} and {second} lead "
            f"Brahmins TV's {slot} roundup."
        )
    else:
        lead_para = f"WATCH {prefix}: {lead} leads Brahmins TV's {slot} roundup."

    highlights = headlines[1:10]
    bullet_block = ""
    if highlights:
        bullet_lines = "\n".join(f"• {h}" for h in highlights)
        bullet_block = f"\n\nKey Headlines in This Bulletin:\n{bullet_lines}"

    watch_url = "https://www.brahminstv.com"
    full_caption = (
        f"{viral_title}\n\n"
        f"{lead_para}{bullet_block}\n\n"
        f"Watch live & read full news summaries: {watch_url}"
    )
    return viral_title, full_caption


def http_json(url, method="GET", headers=None, payload=None, timeout=60, return_headers=False):
    req_headers = dict(headers or {})
    body_bytes = None
    if payload is not None:
        body_bytes = json.dumps(payload).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=body_bytes, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            parsed = json.loads(raw) if raw.strip() else {}
            if return_headers:
                resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                return resp.status, parsed, resp_headers
            return resp.status, parsed
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {err.code} on {url}: {raw[:400]}")


def escape_linkedin_little_text(text):
    out = text.replace("━", "-")
    for ch in ["\\", "|", "{", "}", "@", "[", "]", "(", ")", "<", ">", "*", "_", "~"]:
        out = out.replace(ch, "\\" + ch)
    return out[:2900]


def normalize_org_urn(val):
    s = str(val or "").strip()
    if not s:
        return ""
    return s if s.startswith("urn:li:organization:") else f"urn:li:organization:{s}"


def get_target_linkedin_pages(primary_org_urn):
    candidates = [
        ("BGP_Main", os.getenv("BGP_Main_Company_Id") or os.getenv("BGP_MAIN_COMPANY_ID")),
        ("Unite_Hindus", os.getenv("Unite_Hindus_Company_Id") or os.getenv("UNITE_HINDUS_COMPANY_ID")),
        ("DJP_Main", os.getenv("DJP_Main_Company_Id") or os.getenv("DJP_MAIN_COMPANY_ID")),
        ("DJP_Premium_Placements", os.getenv("DJP_Premium_Placements_Company_Id") or os.getenv("DJP_PREMIUM_PLACEMENTS_COMPANY_ID")),
        ("DJP_Live_Vacancies", os.getenv("DJP_Live_Vacancies_Company_Id") or os.getenv("DJP_LIVE_VACANCIES_COMPANY_ID")),
    ]
    seen = {primary_org_urn}
    targets = []
    for name, raw_urn in candidates:
        urn = normalize_org_urn(raw_urn)
        if urn and urn not in seen:
            seen.add(urn)
            targets.append((name, urn))
    return targets


def reshare_linkedin_post_to_pages(token, rest_headers, primary_org_urn, post_urn):
    if not post_urn or not (post_urn.startswith("urn:li:share:") or post_urn.startswith("urn:li:ugcPost:")):
        print(f"LinkedIn reshare skipped: unexpected post URN '{post_urn}'")
        return

    targets = get_target_linkedin_pages(primary_org_urn)
    if not targets:
        print("LinkedIn reshare skipped: no extra target company IDs configured")
        return

    # Give LinkedIn 5 seconds to index the newly published video post before resharing
    time.sleep(5)

    ugc_headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "X-Restli-Protocol-Version": "2.0.0",
    }

    for page_name, target_urn in targets:
        try:
            _, res, res_headers = http_json(
                "https://api.linkedin.com/v2/ugcPosts",
                method="POST",
                headers=ugc_headers,
                payload={
                    "author": target_urn,
                    "lifecycleState": "PUBLISHED",
                    "responseContext": {
                        "parent": post_urn,
                        "root": post_urn,
                    },
                    "specificContent": {
                        "com.linkedin.ugc.ShareContent": {
                            "shareMediaCategory": "NONE",
                            "shareCommentary": {"text": ""},
                        }
                    },
                    "visibility": {
                        "com.linkedin.ugc.MemberNetworkVisibility": "PUBLIC"
                    },
                },
                return_headers=True,
            )
            reshare_id = res.get("id") or res_headers.get("x-restli-id") or "OK"
            print(f"LinkedIn Reshare published to {page_name} ({target_urn}): {reshare_id}")
        except Exception as ugc_exc:
            print(f"LinkedIn ugcPosts reshare failed for {page_name}, trying /rest/posts fallback: {ugc_exc}")
            try:
                _, res2, res2_headers = http_json(
                    "https://api.linkedin.com/rest/posts",
                    method="POST",
                    headers=rest_headers,
                    payload={
                        "author": target_urn,
                        "commentary": "",
                        "visibility": "PUBLIC",
                        "distribution": {
                            "feedDistribution": "MAIN_FEED",
                            "targetEntities": [],
                            "thirdPartyDistributionChannels": [],
                        },
                        "reshareContext": {
                            "parent": post_urn,
                            "root": post_urn,
                        },
                        "lifecycleState": "PUBLISHED",
                        "isReshareDisabledByAuthor": False,
                    },
                    return_headers=True,
                )
                reshare_id2 = res2_headers.get("x-restli-id") or res2.get("id") or "OK"
                print(f"LinkedIn REST Reshare published to {page_name} ({target_urn}): {reshare_id2}")
            except Exception as rest_exc:
                print(f"LinkedIn Reshare failed for {page_name} ({target_urn}): {rest_exc}")


def get_target_facebook_video_pages():
    raw_json = os.getenv("FB_EXTRA_PAGES_JSON", "").strip()
    if not raw_json:
        return []
    parsed = json.loads(raw_json)
    items = parsed if isinstance(parsed, list) else parsed.get("data", []) if isinstance(parsed, dict) else []
    targets = []
    seen = set()
    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        page_id = str(item.get("pageId") or item.get("id") or "").strip()
        token = str(item.get("pageToken") or item.get("access_token") or "").strip()
        name = str(item.get("name") or f"FB_Page_{idx + 1}").strip()
        if page_id and token and page_id not in seen:
            seen.add(page_id)
            targets.append((name, page_id, token))
    return targets


def _upload_video_to_single_fb_page(page_name, page_id, token, file_size, viral_title, full_caption):
    start_url = f"https://graph-video.facebook.com/{GRAPH_VERSION}/{page_id}/videos"
    _, start_data = http_json(start_url, method="POST", payload={
        "upload_phase": "start",
        "file_size": file_size,
        "access_token": token,
    })
    upload_session_id = start_data["upload_session_id"]
    start_offset = int(start_data["start_offset"])
    end_offset = int(start_data["end_offset"])

    with open(MP4_PATH, "rb") as f:
        while start_offset < file_size:
            f.seek(start_offset)
            chunk = f.read(end_offset - start_offset)
            boundary = f"----BTVBoundary{int(time.time() * 1000)}"
            parts = []
            for k, v in [
                ("access_token", token),
                ("upload_phase", "transfer"),
                ("upload_session_id", str(upload_session_id)),
                ("start_offset", str(start_offset)),
            ]:
                parts.append(
                    f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode("utf-8")
                )
            parts.append(
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"video_file_chunk\"; filename=\"bulletin.mp4\"\r\nContent-Type: video/mp4\r\n\r\n".encode("utf-8")
                + chunk
                + f"\r\n--{boundary}--\r\n".encode("utf-8")
            )
            body = b"".join(parts)
            req = urllib.request.Request(
                start_url,
                data=body,
                headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=180) as resp:
                xfer = json.loads(resp.read().decode("utf-8"))
            start_offset = int(xfer["start_offset"])
            end_offset = int(xfer["end_offset"])

    _, finish_data = http_json(start_url, method="POST", payload={
        "upload_phase": "finish",
        "upload_session_id": upload_session_id,
        "title": viral_title,
        "description": full_caption,
        "published": True,
        "access_token": token,
    })
    print(f"Facebook Video published to {page_name} ({page_id}):", finish_data)


def publish_facebook_video(viral_title, full_caption):
    targets = get_target_facebook_video_pages()
    if not targets:
        print("Facebook skipped: missing or empty FB_EXTRA_PAGES_JSON")
        return

    file_size = os.path.getsize(MP4_PATH)
    errors = []
    for idx, (page_name, page_id, token) in enumerate(targets):
        if idx > 0:
            time.sleep(2)
        try:
            _upload_video_to_single_fb_page(page_name, page_id, token, file_size, viral_title, full_caption)
        except Exception as exc:
            print(f"Facebook publish failed for {page_name} ({page_id}): {exc}")
            errors.append(f"{page_name} ({page_id}): {exc}")

    if len(errors) == len(targets):
        raise RuntimeError("All Facebook video publishes failed: " + " | ".join(errors))


def publish_instagram_reel(full_caption):
    ig_user_id = os.getenv("INSTAGRAM_USER_ID", "").strip()
    token = os.getenv("INSTAGRAM_ACCESS_TOKEN", "").strip()
    if not ig_user_id or not token or not GITHUB_REPOSITORY:
        print("Instagram skipped: missing INSTAGRAM_USER_ID, INSTAGRAM_ACCESS_TOKEN, or GITHUB_REPOSITORY")
        return

    video_url = f"https://github.com/{GITHUB_REPOSITORY}/releases/download/{RELEASE_TAG}/{os.path.basename(MP4_PATH)}"
    create_url = f"https://graph.facebook.com/{GRAPH_VERSION}/{ig_user_id}/media"
    _, container = http_json(create_url, method="POST", payload={
        "media_type": "REELS",
        "video_url": video_url,
        "caption": full_caption[:2150],
        "share_to_feed": True,
        "access_token": token,
    })
    creation_id = container.get("id")
    if not creation_id:
        raise RuntimeError(f"Instagram did not return creation_id: {container}")

    state = "IN_PROGRESS"
    for _ in range(30):
        time.sleep(5)
        status_url = (
            f"https://graph.facebook.com/{GRAPH_VERSION}/{creation_id}"
            f"?fields=status_code,status&access_token={urllib.parse.quote(token)}"
        )
        _, st = http_json(status_url)
        state = st.get("status_code", state)
        if state == "FINISHED":
            break
        if state in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"Instagram Reel processing failed: {st}")

    if state != "FINISHED":
        raise RuntimeError("Instagram Reel processing timed out.")

    pub_url = f"https://graph.facebook.com/{GRAPH_VERSION}/{ig_user_id}/media_publish"
    _, published = http_json(pub_url, method="POST", payload={
        "creation_id": creation_id,
        "access_token": token,
    })
    print("Instagram Reel published:", published)


def publish_linkedin_video(viral_title, full_caption):
    token = os.getenv("LINKEDIN_ACCESS_TOKEN", "").strip()
    org_urn = normalize_org_urn(os.getenv("LINKEDIN_ORG_URN", ""))
    li_version = os.getenv("LINKEDIN_VERSION", "").strip()
    if not token or not org_urn or not li_version:
        print("LinkedIn skipped: missing LINKEDIN_ACCESS_TOKEN, LINKEDIN_ORG_URN, or LINKEDIN_VERSION")
        return

    file_size = os.path.getsize(MP4_PATH)
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "X-Restli-Protocol-Version": "2.0.0",
        "Linkedin-Version": li_version,
    }
    _, init_res = http_json(
        "https://api.linkedin.com/rest/videos?action=initializeUpload",
        method="POST",
        headers=headers,
        payload={
            "initializeUploadRequest": {
                "owner": org_urn,
                "fileSizeBytes": file_size,
                "uploadCaptions": False,
                "uploadThumbnail": False,
            }
        },
    )
    val = init_res.get("value", {})
    video_urn = val.get("video")
    instructions = val.get("uploadInstructions", [])
    upload_token = val.get("uploadToken", "")
    if not video_urn or not instructions:
        raise RuntimeError(f"LinkedIn initializeUpload unexpected response: {init_res}")

    etags = []
    with open(MP4_PATH, "rb") as f:
        for part in instructions:
            first_b = int(part["firstByte"])
            last_b = int(part["lastByte"])
            f.seek(first_b)
            chunk = f.read(last_b - first_b + 1)
            put_req = urllib.request.Request(
                part["uploadUrl"],
                data=chunk,
                headers={"Content-Type": "application/octet-stream"},
                method="PUT",
            )
            with urllib.request.urlopen(put_req, timeout=180) as put_resp:
                etag = put_resp.headers.get("ETag", "").strip('"')
                if etag:
                    etags.append(etag)

    http_json(
        "https://api.linkedin.com/rest/videos?action=finalizeUpload",
        method="POST",
        headers=headers,
        payload={
            "finalizeUploadRequest": {
                "video": video_urn,
                "uploadToken": upload_token,
                "uploadedPartIds": etags,
            }
        },
    )

    for _ in range(18):
        time.sleep(5)
        encoded_urn = urllib.parse.quote(video_urn, safe="")
        _, vid_status = http_json(
            f"https://api.linkedin.com/rest/videos/{encoded_urn}",
            headers=headers,
        )
        if vid_status.get("status") == "AVAILABLE":
            break
        if vid_status.get("status") == "PROCESSING_FAILED":
            raise RuntimeError(f"LinkedIn video processing failed: {vid_status}")

    _, post_res, post_headers = http_json(
        "https://api.linkedin.com/rest/posts",
        method="POST",
        headers=headers,
        payload={
            "author": org_urn,
            "commentary": escape_linkedin_little_text(full_caption),
            "visibility": "PUBLIC",
            "distribution": {
                "feedDistribution": "MAIN_FEED",
                "targetEntities": [],
                "thirdPartyDistributionChannels": [],
            },
            "content": {
                "media": {
                    "title": viral_title[:100],
                    "id": video_urn,
                }
            },
            "lifecycleState": "PUBLISHED",
            "isReshareDisabledByAuthor": False,
        },
        return_headers=True,
    )
    created_post_urn = (
        post_headers.get("x-restli-id")
        or post_res.get("id")
        or post_res.get("urn")
        or ""
    )
    print("LinkedIn Video published:", created_post_urn or post_res)

    if created_post_urn:
        reshare_linkedin_post_to_pages(token, headers, org_urn, created_post_urn)
    else:
        print("LinkedIn reshare skipped: could not read x-restli-id header from LinkedIn response")


def publish_youtube_video(viral_title, full_caption):
    client_id = os.getenv("YOUTUBE_CLIENT_ID", "").strip()
    client_secret = os.getenv("YOUTUBE_CLIENT_SECRET", "").strip()
    refresh_token = os.getenv("YOUTUBE_REFRESH_TOKEN", "").strip()
    playlist_id = os.getenv("YOUTUBE_PLAYLIST_ID", "").strip()

    if not client_id or not client_secret or not refresh_token:
        print("YouTube skipped: missing YOUTUBE_CLIENT_ID, YOUTUBE_CLIENT_SECRET, or YOUTUBE_REFRESH_TOKEN")
        return

    creds = Credentials(
        token=None,
        refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=client_id,
        client_secret=client_secret,
        scopes=[
            "https://www.googleapis.com/auth/youtube.upload",
            "https://www.googleapis.com/auth/youtube",
        ],
    )
    youtube = build("youtube", "v3", credentials=creds, cache_discovery=False)

    yt_title = _trim_at_word_boundary(viral_title, 98)
    yt_description = full_caption[:5000]
    body = {
        "snippet": {
            "title": yt_title,
            "description": yt_description,
            "defaultLanguage": "en-IN",
            "defaultAudioLanguage": "en-IN",
            "tags": [
                "Brahmins TV",
                "News Shots",
                "BTV Top 25 News Shots",
                "News Bulletin",
                "Top 25 News",
                "India News",
                "Tamil Nadu News",
                "Breaking News",
            ],
            "categoryId": "25",
        },
        "status": {
            "privacyStatus": "public",
            "selfDeclaredMadeForKids": False,
        },
    }

    media = MediaFileUpload(MP4_PATH, mimetype="video/mp4", resumable=True)
    request = youtube.videos().insert(
        part="snippet,status",
        body=body,
        media_body=media,
    )

    response = None
    while response is None:
        _, response = request.next_chunk()

    video_id = response.get("id")
    if not video_id:
        raise RuntimeError(f"YouTube upload returned no video id: {response}")

    print(f"YouTube Video published: https://www.youtube.com/watch?v={video_id}")

    if playlist_id:
        pl_res = youtube.playlistItems().insert(
            part="snippet",
            body={
                "snippet": {
                    "playlistId": playlist_id,
                    "resourceId": {
                        "kind": "youtube#video",
                        "videoId": video_id,
                    },
                }
            },
        ).execute()
        print(f"Added video {video_id} to playlist {playlist_id}:", pl_res.get("id"))


def main():
    if not os.path.exists(MP4_PATH):
        raise FileNotFoundError(f"Bulletin MP4 not found at {MP4_PATH}")

    viral_title, full_caption = build_viral_copy()
    print("=== VIRAL TITLE ===")
    print(viral_title)
    print("=== CAPTION PREVIEW ===")
    print(full_caption)

    errors = []
    for name, fn in [
        ("Facebook", lambda: publish_facebook_video(viral_title, full_caption)),
        ("Instagram", lambda: publish_instagram_reel(full_caption)),
        ("LinkedIn", lambda: publish_linkedin_video(viral_title, full_caption)),
        ("YouTube", lambda: publish_youtube_video(viral_title, full_caption)),
    ]:
        try:
            fn()
        except Exception as exc:
            print(f"{name} publish failed: {exc}")
            errors.append(f"{name}: {exc}")

    if len(errors) == 4:
        raise RuntimeError("All social bulletin publishes failed: " + " | ".join(errors))


if __name__ == "__main__":
    main()
