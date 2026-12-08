/**
 * ============================================================================
 * MANDATORY CODE GENERATION & MAINTENANCE RULES
 * ============================================================================
 * 1. RETAIN EXISTING FUNCTIONS: Never rewrite, remove, or alter existing
 *    functions or working behavior. Modify ONLY the specific error or
 *    configuration block requested.
 * 2. FULL COPY-PASTE OUTPUT: Provide the complete replacement code in a code
 *    box when generating full copy-paste code, unless plain text outside a
 *    code box is explicitly requested.
 * 3. PRESERVE CORE BEHAVIOR: Keep escapeLinkedInCommentary_(), 3500ms reshare
 *    pacing, 5000ms retry, and all 5 target LinkedIn pages (BGP_Main,
 *    Unite_Hindus, DJP_Main, DJP_Premium_Placements, DJP_Live_Vacancies)
 *    intact. Currently running directly on Deva's token until Sudha's app
 *    approval is confirmed.
 *
 * WHAT IS INSIDE THIS FILE (MAP OF EXISTING FUNCTIONS & FLOW):
 * - buildFormattedMessage_(body): Builds post text from message/post_text/text
 *   or article title/summary/url.
 * - extractDriveId_(url) & buildImageCandidateUrls_(body): Resolves BTV news
 *   shot URLs, Google Drive URLs, and raw image URLs.
 * - fetchValidImageBytes_(candidateUrls): Downloads and validates image bytes.
 * - getTargetFacebookPages_(env) & publishSingleFacebookPost_(...): Publishes
 *   to primary and extra Facebook pages with binary/URL/feed fallback.
 * - waitForIgContainerReady_(...) & publishSingleIgImage_(...): Publishes
 *   media containers to Instagram.
 * - normalizeOrgUrn_(), normalizeLinkedInPostUrn_(),
 *   escapeLinkedInCommentary_(), getTargetLinkedInPages_(),
 *   linkedInRestHeaders_(), reshareLinkedInPostToOrg_(),
 *   attemptLinkedInPost_(...): Handles LinkedIn image upload, primary post,
 *   and reshares across target pages.
 * - onRequestPost(context), onRequestGet(), jsonResponse(...): Cloudflare
 *   Pages Function entry point and response helper.
 * ============================================================================
 */

function buildFormattedMessage_(body) {
  const raw = String(body.message || body.post_text || body.text || "").trim();
  if (raw) {
    return raw;
  }

  const article = body.article && typeof body.article === "object" ? body.article : null;
  if (!article) return "";

  const headline = String(article.title || article.headline || "").trim();
  const summary = String(article.summary || "").trim();
  const url = String(article.url || article.link || "").trim();

  const parts = [];
  if (headline) parts.push(headline);
  if (summary) parts.push(summary);
  if (url) parts.push("Read the news summary: " + url);
  return parts.join("\n\n").trim();
}

function extractDriveId_(url) {
  const s = String(url || "").trim();
  if (!s) return "";
  const m1 = s.match(/\/d\/([a-zA-Z0-9_-]+)/);
  if (m1 && m1[1]) return m1[1];
  const m2 = s.match(/[?&]id=([a-zA-Z0-9_-]+)/);
  if (m2 && m2[1]) return m2[1];
  return "";
}

function buildImageCandidateUrls_(body) {
  const article = body.article && typeof body.article === "object" ? body.article : {};
  const raw = String(
    body.imageUrl ||
    body.image_url ||
    body.photoUrl ||
    body.mediaUrl ||
    article.imageUrl ||
    article.image_url ||
    article.instagram_image_url ||
    ""
  ).trim();

  const candidates = [];
  const newsId = String(article.newsId || body.text_id || "").trim();
  if (newsId && /^BTV-/i.test(newsId)) {
    candidates.push(`https://www.brahminstv.com/news-shot-image/?storyKey=${encodeURIComponent(newsId)}`);
  }
  const driveId = extractDriveId_(raw);
  if (driveId) {
    const lh3 = `https://lh3.googleusercontent.com/d/${driveId}`;
    const uc = `https://drive.google.com/uc?export=download&id=${driveId}`;
    if (!candidates.includes(lh3)) candidates.push(lh3);
    if (!candidates.includes(uc)) candidates.push(uc);
  }
  if (raw && !candidates.includes(raw)) {
    candidates.push(raw);
  }
  return candidates;
}

async function fetchValidImageBytes_(candidateUrls) {
  for (const url of candidateUrls) {
    try {
      const resp = await fetch(url, {
        redirect: "follow",
        headers: {
          "User-Agent": "Mozilla/5.0 (compatible; BrahminsTVPublisher/1.0)"
        }
      });
      if (!resp.ok) continue;
      const contentType = String(resp.headers.get("content-type") || "").toLowerCase().split(";")[0].trim();
      const bytes = await resp.arrayBuffer();
      if (!bytes || bytes.byteLength < 1024) continue;
      if (contentType && !contentType.startsWith("image/")) continue;
      return {
        bytes,
        contentType: contentType || "image/jpeg",
        resolvedUrl: url
      };
    } catch {
      // Try next candidate URL
    }
  }
  return null;
}

function getTargetFacebookPages_(env) {
  const primaryPageId = String(env.FACEBOOK_PAGE_ID || "").trim();
  const primaryToken = String(env.FACEBOOK_PAGE_ACCESS_TOKEN || env.FB_PAGE_TOKEN || env.META_PAGE_TOKEN || "").trim();

  const pages = [];
  const seen = new Set();
  let jsonError = "";

  if (primaryPageId && primaryToken) {
    seen.add(primaryPageId);
    pages.push({
      name: "Brahmins_TV_Primary",
      pageId: primaryPageId,
      pageToken: primaryToken
    });
  }

  const rawJson = String(env.FB_EXTRA_PAGES_JSON || "").trim();
  if (rawJson) {
    try {
      const parsed = JSON.parse(rawJson);
      const list = Array.isArray(parsed)
        ? parsed
        : Array.isArray(parsed?.data)
          ? parsed.data
          : [];

      for (let i = 0; i < list.length; i++) {
        const item = list[i] || {};
        const pageId = String(item.pageId || item.id || "").trim();
        const pageToken = String(item.pageToken || item.access_token || "").trim();
        const name = String(item.name || `Page_${i + 1}`).trim();
        if (!pageId || !pageToken || seen.has(pageId)) continue;
        seen.add(pageId);
        pages.push({ name, pageId, pageToken });
      }
    } catch (err) {
      jsonError = `Invalid FB_EXTRA_PAGES_JSON: ${err?.message || "JSON parse error"}`;
    }
  }

  return { pages, jsonError };
}

async function publishSingleFacebookPost_(fbPageId, fbToken, imageCandidates, cachedImgAsset, message) {
  const photosEndpoint = `https://graph.facebook.com/v21.0/${encodeURIComponent(fbPageId)}/photos`;
  let lastError = "Facebook publish failed";

  if (cachedImgAsset || imageCandidates.length > 0) {
    if (cachedImgAsset) {
      try {
        const ext = cachedImgAsset.contentType.includes("png")
          ? "png"
          : cachedImgAsset.contentType.includes("webp")
            ? "webp"
            : "jpg";
        const form = new FormData();
        form.append("access_token", fbToken);
        form.append("caption", message);
        form.append("source", new Blob([cachedImgAsset.bytes], { type: cachedImgAsset.contentType }), `post.${ext}`);

        const fbBinaryRes = await fetch(photosEndpoint, {
          method: "POST",
          body: form
        });
        const fbBinaryData = await fbBinaryRes.json().catch(() => ({}));
        if (fbBinaryRes.ok && (fbBinaryData.post_id || fbBinaryData.id)) {
          return { ok: true, id: fbBinaryData.post_id || fbBinaryData.id };
        }
        lastError = fbBinaryData?.error?.message || `Binary upload HTTP ${fbBinaryRes.status}`;
      } catch (err) {
        lastError = err?.message || "Facebook binary photo upload error";
      }
    }

    for (const candidateUrl of imageCandidates) {
      try {
        const params = new URLSearchParams({
          access_token: fbToken,
          url: candidateUrl,
          caption: message
        });
        const fbRes = await fetch(photosEndpoint, {
          method: "POST",
          headers: { "Content-Type": "application/x-www-form-urlencoded" },
          body: params.toString()
        });
        const fbData = await fbRes.json().catch(() => ({}));
        if (fbRes.ok && (fbData.post_id || fbData.id)) {
          return { ok: true, id: fbData.post_id || fbData.id };
        }
        lastError = fbData?.error?.message || `HTTP ${fbRes.status}`;
      } catch (err) {
        lastError = err?.message || "Facebook URL photo upload error";
      }
    }
  }

  try {
    const params = new URLSearchParams({
      access_token: fbToken,
      message
    });
    const fbRes = await fetch(`https://graph.facebook.com/v21.0/${encodeURIComponent(fbPageId)}/feed`, {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: params.toString()
    });
    const fbData = await fbRes.json().catch(() => ({}));
    if (!fbRes.ok) {
      return { ok: false, error: `${lastError} | Feed fallback: ${fbData?.error?.message || `HTTP ${fbRes.status}`}` };
    }
    return { ok: true, id: fbData.post_id || fbData.id || "OK", fallback: "feed" };
  } catch (err) {
    return { ok: false, error: `${lastError} | Feed fallback: ${err?.message || "Facebook feed request failed"}` };
  }
}

async function waitForIgContainerReady_(containerId, igToken) {
  await new Promise((r) => setTimeout(r, 3000));
  for (let i = 0; i < 8; i++) {
    const statusRes = await fetch(
      `https://graph.facebook.com/v21.0/${encodeURIComponent(containerId)}?fields=status_code,status&access_token=${encodeURIComponent(igToken)}`
    );
    const statusData = await statusRes.json().catch(() => ({}));
    const code = String(statusData.status_code || "").toUpperCase();
    if (code === "FINISHED" || code === "PUBLISHED") return { ok: true };
    if (code === "ERROR" || code === "EXPIRED") {
      return { ok: false, error: statusData.status || `Instagram container ${code}` };
    }
    await new Promise((r) => setTimeout(r, 2000));
  }
  return { ok: false, error: "Instagram media container timed out before FINISHED" };
}

async function publishSingleIgImage_(igUserId, igToken, imageUrl, caption) {
  const createRes = await fetch(`https://graph.facebook.com/v21.0/${encodeURIComponent(igUserId)}/media`, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({
      image_url: imageUrl,
      caption,
      access_token: igToken
    }).toString()
  });
  const createData = await createRes.json().catch(() => ({}));
  if (!createRes.ok || !createData.id) {
    return { ok: false, error: createData?.error?.message || `HTTP ${createRes.status}` };
  }

  const ready = await waitForIgContainerReady_(createData.id, igToken);
  if (!ready.ok) {
    return { ok: false, error: ready.error };
  }

  const pubRes = await fetch(`https://graph.facebook.com/v21.0/${encodeURIComponent(igUserId)}/media_publish`, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({
      creation_id: createData.id,
      access_token: igToken
    }).toString()
  });
  const pubData = await pubRes.json().catch(() => ({}));
  if (!pubRes.ok || !pubData.id) {
    return { ok: false, error: pubData?.error?.message || `HTTP ${pubRes.status}` };
  }
  return { ok: true, id: pubData.id };
}

function normalizeOrgUrn_(val) {
  const s = String(val || "").trim();
  if (!s) return "";
  return s.startsWith("urn:li:organization:") ? s : `urn:li:organization:${s}`;
}

function normalizeLinkedInPostUrn_(rawUrn) {
  let s = String(rawUrn || "").trim();
  if (!s) return "";
  try {
    s = decodeURIComponent(s);
  } catch {
    // Keep original if not URL-encoded
  }
  const match = s.match(/(urn:li:(?:ugcPost|share|post):[A-Za-z0-9:_-]+)/i);
  return match && match[1] ? match[1] : s;
}

function escapeLinkedInCommentary_(text) {
  return String(text || "").replace(/([()\[\]{}<>@*_|~\\])/g, "\\$1");
}

function getTargetLinkedInPages_(env, primaryOrgUrn) {
  const configured = [
    { name: "BGP_Main", urn: normalizeOrgUrn_(env.BGP_Main_Company_Id || env.BGP_MAIN_COMPANY_ID) },
    { name: "Unite_Hindus", urn: normalizeOrgUrn_(env.Unite_Hindus_Company_Id || env.UNITE_HINDUS_COMPANY_ID) },
    { name: "DJP_Main", urn: normalizeOrgUrn_(env.DJP_Main_Company_Id || env.DJP_MAIN_COMPANY_ID) },
    { name: "DJP_Premium_Placements", urn: normalizeOrgUrn_(env.DJP_Premium_Placements_Company_Id || env.DJP_PREMIUM_PLACEMENTS_COMPANY_ID) },
    { name: "DJP_Live_Vacancies", urn: normalizeOrgUrn_(env.DJP_Live_Vacancies_Company_Id || env.DJP_LIVE_VACANCIES_COMPANY_ID) }
  ];

  const seen = new Set([primaryOrgUrn]);
  const targets = [];
  for (const item of configured) {
    if (item.urn && !seen.has(item.urn)) {
      seen.add(item.urn);
      targets.push(item);
    }
  }
  return targets;
}

const LINKEDIN_API_VERSION = "202601";

function linkedInRestHeaders_(liToken) {
  return {
    "Authorization": `Bearer ${liToken}`,
    "Content-Type": "application/json",
    "LinkedIn-Version": LINKEDIN_API_VERSION,
    "X-Restli-Protocol-Version": "2.0.0"
  };
}

async function reshareLinkedInPostToOrg_(liToken, targetOrgUrn, parentPostUrn) {
  const payload = JSON.stringify({
    author: targetOrgUrn,
    commentary: "",
    visibility: "PUBLIC",
    distribution: {
      feedDistribution: "MAIN_FEED",
      targetEntities: [],
      thirdPartyDistributionChannels: []
    },
    reshareContext: {
      parent: parentPostUrn
    },
    lifecycleState: "PUBLISHED",
    isReshareDisabledByAuthor: false
  });

  let lastError = "Reshare failed";
  for (let attempt = 0; attempt < 2; attempt++) {
    if (attempt > 0) {
      await new Promise((r) => setTimeout(r, 5000));
    }
    const res = await fetch("https://api.linkedin.com/rest/posts", {
      method: "POST",
      headers: linkedInRestHeaders_(liToken),
      body: payload
    });
    const data = await res.json().catch(() => ({}));
    if (res.ok) {
      return {
        ok: true,
        id: normalizeLinkedInPostUrn_(res.headers.get("x-restli-id") || res.headers.get("location") || data.id) || "OK"
      };
    }
    lastError = `HTTP ${res.status}: ${data?.message || JSON.stringify(data)}`;
    if (res.status === 401 || res.status === 403) {
      break;
    }
  }
  return { ok: false, error: lastError };
}

async function attemptLinkedInPost_(liToken, liOrgUrn, message, imageCandidates, sharedImgAsset) {
  let imageUrn = "";
  let imageNote = "";

  if (imageCandidates.length > 0) {
    const imgAsset = sharedImgAsset || (await fetchValidImageBytes_(imageCandidates));
    if (!imgAsset) {
      imageNote = "Image fetch failed or returned non-image";
    } else {
      const initRes = await fetch("https://api.linkedin.com/rest/images?action=initializeUpload", {
        method: "POST",
        headers: linkedInRestHeaders_(liToken),
        body: JSON.stringify({
          initializeUploadRequest: {
            owner: liOrgUrn
          }
        })
      });
      const initData = await initRes.json().catch(() => ({}));
      const uploadUrl = initData?.value?.uploadUrl || "";
      const candidateImageUrn = initData?.value?.image || "";
      if (!initRes.ok || !uploadUrl || !candidateImageUrn) {
        imageNote = `LinkedIn initializeUpload HTTP ${initRes.status}: ${initData?.message || JSON.stringify(initData)}`;
      } else {
        const upRes = await fetch(uploadUrl, {
          method: "PUT",
          headers: {
            "Authorization": `Bearer ${liToken}`,
            "Content-Type": imgAsset.contentType
          },
          body: imgAsset.bytes
        });
        if (!upRes.ok) {
          imageNote = `LinkedIn binary upload HTTP ${upRes.status}`;
        } else {
          imageUrn = candidateImageUrn;
        }
      }
    }
  }

  const postBody = {
    author: liOrgUrn,
    commentary: escapeLinkedInCommentary_(message),
    visibility: "PUBLIC",
    distribution: {
      feedDistribution: "MAIN_FEED",
      targetEntities: [],
      thirdPartyDistributionChannels: []
    },
    lifecycleState: "PUBLISHED",
    isReshareDisabledByAuthor: false
  };

  if (imageUrn) {
    postBody.content = {
      media: {
        title: "SDGC Update",
        id: imageUrn
      }
    };
  }

  const liRes = await fetch("https://api.linkedin.com/rest/posts", {
    method: "POST",
    headers: linkedInRestHeaders_(liToken),
    body: JSON.stringify(postBody)
  });
  const liData = await liRes.json().catch(() => ({}));
  if (!liRes.ok) {
    return {
      ok: false,
      status: liRes.status,
      error: `HTTP ${liRes.status}: ${liData?.message || JSON.stringify(liData)}`
    };
  }

  const primaryPostUrn = normalizeLinkedInPostUrn_(
    liRes.headers.get("x-restli-id") || liRes.headers.get("location") || liData.id || ""
  );
  return {
    ok: true,
    postUrn: primaryPostUrn || "OK",
    imageNote
  };
}

export async function onRequestPost(context) {
  const { request, env } = context;

  const secret = String(env.SOCIAL_PUBLISH_SECRET || "").trim();
  const providedSecret = String(request.headers.get("x-social-publisher-secret") || "").trim();
  if (!secret || providedSecret !== secret) {
    return jsonResponse({ ok: false, error: "Unauthorized" }, 401);
  }

  let body;
  try {
    body = await request.json();
  } catch {
    return jsonResponse({ ok: false, error: "Invalid JSON body" }, 400);
  }

  const actor = "deva";
  const mode = String(body.mode || "").trim().toLowerCase();
  const message = buildFormattedMessage_(body);
  const imageCandidates = buildImageCandidateUrls_(body);

  if (!message) {
    return jsonResponse({ ok: false, error: "Missing message" }, 400);
  }

  const platforms = Array.isArray(body.platforms) && body.platforms.length
    ? body.platforms.map((p) => String(p).toLowerCase())
    : ["facebook", "instagram", "linkedin"];

  const results = {
    ok: true,
    actor,
    mode: mode || "default",
    text_id: body.text_id || body.article?.newsId || null,
    fb_post_id: null,
    fb_extra_posts: {},
    ig_post_id: null,
    li_post_id: null,
    li_token_source: null,
    li_reshares: {},
    errors: {}
  };

  let sharedImgAsset = null;
  if (imageCandidates.length > 0 && (platforms.includes("facebook") || platforms.includes("linkedin"))) {
    sharedImgAsset = await fetchValidImageBytes_(imageCandidates);
  }

  if (platforms.includes("facebook")) {
    const { pages: fbTargets, jsonError } = getTargetFacebookPages_(env);
    if (jsonError) {
      results.errors.facebook_json = jsonError;
    }
    if (!fbTargets.length) {
      results.errors.facebook = jsonError || "Missing FACEBOOK_PAGE_ID / token or valid FB_EXTRA_PAGES_JSON";
    } else {
      for (let i = 0; i < fbTargets.length; i++) {
        const target = fbTargets[i];
        const label = `${target.name}_${target.pageId}`;
        if (i > 0) {
          await new Promise((r) => setTimeout(r, 1500));
        }
        const fbRes = await publishSingleFacebookPost_(
          target.pageId,
          target.pageToken,
          imageCandidates,
          sharedImgAsset,
          message
        );
        if (fbRes.ok) {
          if (i === 0) results.fb_post_id = fbRes.id;
          results.fb_extra_posts[label] = fbRes.id;
        } else {
          results.errors[`facebook_${label}`] = fbRes.error;
        }
      }
    }
  }

  if (platforms.includes("instagram")) {
    const igUserId = String(env.INSTAGRAM_BUSINESS_ACCOUNT_ID || env.INSTAGRAM_USER_ID || env.IG_USER_ID || "").trim();
    const igToken = String(env.INSTAGRAM_ACCESS_TOKEN || env.FACEBOOK_PAGE_ACCESS_TOKEN || env.FB_PAGE_TOKEN || env.META_PAGE_TOKEN || "").trim();
    if (!igUserId || !igToken) {
      results.errors.instagram = "Missing INSTAGRAM_USER_ID / INSTAGRAM_BUSINESS_ACCOUNT_ID or token env var";
    } else if (!imageCandidates.length) {
      results.errors.instagram = "Instagram requires an imageUrl";
    } else {
      try {
        let lastIgErr = "Instagram media publish failed";
        for (const candidateUrl of imageCandidates) {
          const igAttempt = await publishSingleIgImage_(igUserId, igToken, candidateUrl, message.slice(0, 2200));
          if (igAttempt.ok) {
            results.ig_post_id = igAttempt.id;
            lastIgErr = "";
            break;
          }
          lastIgErr = igAttempt.error;
        }
        if (!results.ig_post_id) {
          results.errors.instagram = lastIgErr;
        }
      } catch (err) {
        results.errors.instagram = err?.message || "Instagram request failed";
      }
    }
  }

  if (platforms.includes("linkedin")) {
    const devaToken = String(env.LINKEDIN_ACCESS_TOKEN || "").replace(/^["']+|["']+$/g, "").trim();
    const devaOrgUrn = normalizeOrgUrn_(env.LINKEDIN_ORG_URN);

    if (!devaToken || !devaOrgUrn) {
      results.li_token_source = "MISSING_DEVA_TOKEN_OR_ORG_URN";
      results.errors.linkedin = "Missing LINKEDIN_ACCESS_TOKEN or LINKEDIN_ORG_URN env var";
    } else {
      try {
        results.li_token_source = `LINKEDIN_ACCESS_TOKEN(len:${devaToken.length})`;

        const attempt = await attemptLinkedInPost_(
          devaToken,
          devaOrgUrn,
          message,
          imageCandidates,
          sharedImgAsset
        );

        if (attempt.ok) {
          results.li_post_id = attempt.postUrn;
          if (attempt.imageNote) {
            results.errors.linkedin_image = attempt.imageNote;
          }

          if (attempt.postUrn && attempt.postUrn.startsWith("urn:li:")) {
            const targetPages = getTargetLinkedInPages_(env, devaOrgUrn);
            if (!targetPages.length) {
              results.errors.linkedin_reshares_config = "No LinkedIn reshare target company IDs found in Cloudflare env";
            } else {
              await new Promise((r) => setTimeout(r, 2500));
              for (let pIdx = 0; pIdx < targetPages.length; pIdx++) {
                const page = targetPages[pIdx];
                if (pIdx > 0) {
                  await new Promise((r) => setTimeout(r, 3500));
                }
                try {
                  const reshare = await reshareLinkedInPostToOrg_(
                    devaToken,
                    page.urn,
                    attempt.postUrn
                  );
                  if (reshare.ok) {
                    results.li_reshares[page.name] = reshare.id;
                  } else {
                    results.errors[`linkedin_reshare_${page.name}`] = reshare.error;
                  }
                } catch (reErr) {
                  results.errors[`linkedin_reshare_${page.name}`] = reErr?.message || "Reshare failed";
                }
              }
            }
          }
        } else {
          results.errors.linkedin = attempt.error;
        }
      } catch (err) {
        results.errors.linkedin = err?.message || "LinkedIn request failed";
      }
    }
  }

  const hasAnySuccess = Boolean(results.fb_post_id || Object.keys(results.fb_extra_posts).length || results.ig_post_id || results.li_post_id);
  if (!hasAnySuccess && Object.keys(results.errors).length > 0) {
    results.ok = false;
    return jsonResponse(results, 502);
  }

  return jsonResponse(results, 200);
}

export async function onRequestGet() {
  return jsonResponse({ ok: false, error: "Method Not Allowed" }, 405);
}

function jsonResponse(obj, status = 200) {
  return new Response(JSON.stringify(obj), {
    status,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store"
    }
  });
}
