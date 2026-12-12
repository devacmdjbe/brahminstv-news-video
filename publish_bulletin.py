#!/usr/bin/env python3
"""
============================================================================
BRAHMINS TV — NEWS BULLETIN PUBLISHER (publish_bulletin.py)
============================================================================
MANDATORY CODE GENERATION & MAINTENANCE RULES:
  1. CONSOLIDATED 8-PAGE FACEBOOK ROUTING: Read FB_PAGES_JSON (or
     FB_EXTRA_PAGES_JSON fallback), pair each page's dedicated token with
     its matching page_id on Graph API v21.0 /videos with full caption/
     description, isolate failures per page with a 2.5s delay between pages,
     log every page's HTTP status and post_id or Graph error, and fail the
     step only if 0 of 8 pages succeed (or bridge via /api/social-publish
     when configured).
  2. NO SILENT DROPS OR BREAKING CHANGES: Keep Instagram Reels, Brahmins TV
     LinkedIn, and YouTube publishing intact without letting one channel
     silently drop or break the run.
============================================================================
"""
