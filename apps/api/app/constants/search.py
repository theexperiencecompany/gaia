"""
Search Constants.

Constants for search service operations including content limits and timeouts.
"""

# Max redirect hops an outbound fetch follows manually (each hop is SSRF-checked).
MAX_HTTPX_REDIRECTS = 5

# crawl4ai defaults
CRAWL4AI_PAGE_TIMEOUT_MS = 30_000
CRAWL4AI_WAIT_UNTIL = "domcontentloaded"

# Process-wide cap on concurrent headless-browser instances (150-400 MB each
# on Chromium, lighter contexts on Obscura). Override via CRAWL4AI_MAX_BROWSERS.
# Minimum 1; 0/negative would deadlock all crawler access.
CRAWL4AI_DEFAULT_MAX_BROWSERS = 2
CRAWL4AI_MIN_MAX_BROWSERS = 1

# Single-page crawl timeout (used by utility fallbacks)
CRAWL4AI_SINGLE_TOTAL_TIMEOUT_SECONDS = 35.0

# A per-URL wall budget is crawl4ai's page_timeout (bounds navigation only) plus
# this margin for post-navigation work: markdown generation, BM25 filtering,
# full-page scroll. Without it, a heavy page is cut off mid-extraction.
CRAWL4AI_PROCESSING_MARGIN_SECONDS = 45.0

# Obscura's share of a batch's time; Chrome gets the rest for the pages Obscura failed.
CRAWL_OBSCURA_TIME_SHARE = 0.5
# Obscura reading less raw markdown than this off a page may have missed it: Chrome reads it too.
CRAWL_THIN_PAGE_CHARS = 200
# Chrome's reading replaces a thin one only when it is this many times longer.
CRAWL_CHROME_MIN_GAIN = 2

# Deep research crawl batch settings
DEEP_RESEARCH_CRAWL4AI_BATCH_TIMEOUT_SECONDS = 120.0
DEEP_RESEARCH_CRAWL4AI_SEMAPHORE_COUNT = 5
DEEP_RESEARCH_FALLBACK_SEMAPHORE_COUNT = 5

PROFILE_CRAWL_CONTENT_MAX_CHARS = 50_000

# A cancellation landing while __aexit__ awaits close() orphans the driver
# (~50-130 MB each; observed accumulating for days in prod), so teardown is
# shielded from cancellation and a periodic reaper kills leftover drivers.
CRAWL4AI_CLOSE_TIMEOUT_SECONDS = 15.0
BROWSER_REAPER_INTERVAL_SECONDS = 300.0
# Must exceed the worst-case legitimate lifetime: a deep-research batch (120s)
# that falls back to sequential recovery can hold a browser for several
# minutes. 30 minutes is far above any real crawl, far below prod leak ages.
BROWSER_REAPER_MAX_AGE_SECONDS = 1800.0
