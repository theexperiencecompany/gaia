"""web_perf_budgets.py — ratcheted bundle, CSS, runtime, and local-dev ceilings for apps/web.

Single source of truth read by:
- apps/web/scripts/verify-page-bundles.mjs (gzipped JS/CSS budgets & forbidden-source bans)
- tools/web-review/perf-invariants.mjs (deterministic CDP & behavioral runtime ceilings)
- scripts/ci/check_web_perf_config.py (local next dev heap cap & config invariants)

Ratcheted by scripts/ci/baselines.py (baseline-growth): adding a route, metric, or banned
dependency tightens monitoring, while raising any ceiling or removing any entry requires
explicit founder approval in the diff plus an org-member GitHub approval.
"""

from __future__ import annotations

from collections.abc import Mapping
import json

# Gzipped first-load JS budgets per prerendered route (KB) — measured size + ~6-8% headroom.
WEB_JS_BUDGETS_KB: Mapping[str, int] = {
    "en": 330,
    "en/pricing": 385,
    "en/compare/motion": 345,
    "en/for/consultants": 365,
    "en/blog/why-open-source": 565,
    "en/login": 300,
    "en/signup": 300,
    "en/c": 760,
    "en/settings/account": 615,
    "en/pins": 620,
    "en/workflows": 675,
    "en/briefings": 650,
    "en/integrations": 780,
    "en/todos": 820,
    "en/dashboard": 885,
}

# Gzipped render-blocking CSS budgets per prerendered route (KB) — measured size + ~10-12% headroom.
WEB_CSS_BUDGETS_KB: Mapping[str, int] = {
    "en": 65,
    "en/pricing": 68,
    "en/compare/motion": 45,
    "en/for/consultants": 65,
    "en/blog/why-open-source": 52,
    "en/login": 66,
    "en/signup": 66,
    "en/c": 78,
    "en/settings/account": 78,
    "en/pins": 78,
    "en/workflows": 78,
    "en/briefings": 78,
    "en/integrations": 78,
    "en/todos": 78,
    "en/dashboard": 78,
}

# Deterministic runtime performance & resource ceilings checked by perf-invariants.mjs.
WEB_RUNTIME_BUDGETS: Mapping[str, int | float] = {
    "cold_c_duplicate_api_calls_max": 0,
    "cold_c_dom_nodes_max": 1200,
    "cold_c_js_heap_mb_max": 45,
    "image_oversize_ratio_max": 3.5,
    "typing_layouts_max": 30,
    "typing_recalc_styles_max": 120,
    "typing_ls_writes_max": 2,
    "warm_nav_api_calls_max": 2,
    "warm_nav_todo_route_api_calls_max": 5,
    "warm_nav_listener_growth_max": 250,
    "warm_chat_rsc_requests_max": 0,
    "warm_chat_switch_layouts_max": 15,
    "warm_chat_switch_recalc_styles_max": 60,
}

# Local developer server resource ceilings checked by check_web_perf_config.py.
WEB_DEV_BUDGETS: Mapping[str, int] = {
    "dev_node_max_old_space_mb": 1024,
}

# Source-map regex patterns that must never enter landing/marketing pages' eager scripts.
WEB_FORBIDDEN_LANDING_SOURCES: tuple[tuple[str, str], ...] = (
    ("dexie", r"node_modules/(?:\.pnpm/[^/]+/node_modules/)?dexie/"),
    ("posthog-js", r"node_modules/(?:\.pnpm/[^/]+/node_modules/)?posthog-js/"),
    ("chat IndexedDB store", r"apps/web/src/lib/db/"),
    ("chat stream engine", r"apps/web/src/features/chat/stream/"),
)

# Heavy or dev-only modules that must never enter any authenticated app route's initial scripts.
WEB_FORBIDDEN_APP_SOURCES: tuple[tuple[str, str], ...] = (
    ("highlight.js", r"node_modules/(?:\.pnpm/[^/]+/node_modules/)?highlight\.js/"),
    ("refractor", r"node_modules/(?:\.pnpm/[^/]+/node_modules/)?refractor/"),
    ("mermaid", r"node_modules/(?:\.pnpm/[^/]+/node_modules/)?mermaid/"),
    ("livekit-client", r"node_modules/(?:\.pnpm/[^/]+/node_modules/)?livekit-client/"),
    ("onnxruntime-web", r"node_modules/(?:\.pnpm/[^/]+/node_modules/)?onnxruntime-web/"),
    ("maplibre-gl", r"node_modules/(?:\.pnpm/[^/]+/node_modules/)?maplibre-gl/"),
    ("recharts", r"node_modules/(?:\.pnpm/[^/]+/node_modules/)?recharts/"),
    ("@tiptap", r"node_modules/(?:\.pnpm/[^/]+/node_modules/)?@tiptap/"),
    (
        "@supermemory/memory-graph",
        r"node_modules/(?:\.pnpm/[^/]+/node_modules/)?@supermemory/memory-graph/",
    ),
    ("streamdown", r"node_modules/(?:\.pnpm/[^/]+/node_modules/)?streamdown/"),
    ("katex", r"node_modules/(?:\.pnpm/[^/]+/node_modules/)?katex/"),
    ("ModelSelectorDevControls", r"ModelSelectorDevControls"),
    ("agentation", r"node_modules/(?:\.pnpm/[^/]+/node_modules/)?agentation/"),
    (
        "@radix-ui/react-accordion",
        r"node_modules/(?:\.pnpm/[^/]+/node_modules/)?@radix-ui/react-accordion/",
    ),
    (
        "@radix-ui/react-tooltip",
        r"node_modules/(?:\.pnpm/[^/]+/node_modules/)?@radix-ui/react-tooltip/",
    ),
    (
        "@radix-ui/react-context-menu",
        r"node_modules/(?:\.pnpm/[^/]+/node_modules/)?@radix-ui/react-context-menu/",
    ),
)

# Heavy route-specific packages banned from /en/c and strict app routes.
WEB_FORBIDDEN_CHAT_SOURCES: tuple[tuple[str, str], ...] = (
    ("cronstrue", r"node_modules/(?:\.pnpm/[^/]+/node_modules/)?cronstrue/"),
    ("fuse.js", r"node_modules/(?:\.pnpm/[^/]+/node_modules/)?fuse\.js/"),
    (
        "@radix-ui/react-dropdown-menu",
        r"node_modules/(?:\.pnpm/[^/]+/node_modules/)?@radix-ui/react-dropdown-menu/",
    ),
    (
        "@radix-ui/react-avatar",
        r"node_modules/(?:\.pnpm/[^/]+/node_modules/)?@radix-ui/react-avatar/",
    ),
)

# CSS selectors banned from landing pages' render-blocking stylesheets.
WEB_FORBIDDEN_LANDING_CSS: tuple[tuple[str, str], ...] = (
    ("OpenUI component styles", ".openui-card"),
)


def dump_json() -> str:
    """Serialize all web performance budgets and ban lists for Node scripts."""
    return json.dumps(
        {
            "jsBudgetsKB": dict(WEB_JS_BUDGETS_KB),
            "cssBudgetsKB": dict(WEB_CSS_BUDGETS_KB),
            "runtimeBudgets": dict(WEB_RUNTIME_BUDGETS),
            "devBudgets": dict(WEB_DEV_BUDGETS),
            "forbiddenLandingSources": [
                {"label": label, "pattern": pattern}
                for label, pattern in WEB_FORBIDDEN_LANDING_SOURCES
            ],
            "forbiddenAppSources": [
                {"label": label, "pattern": pattern} for label, pattern in WEB_FORBIDDEN_APP_SOURCES
            ],
            "forbiddenChatSources": [
                {"label": label, "pattern": pattern}
                for label, pattern in WEB_FORBIDDEN_CHAT_SOURCES
            ],
            "forbiddenLandingCss": [
                {"label": label, "needle": needle} for label, needle in WEB_FORBIDDEN_LANDING_CSS
            ],
        }
    )


if __name__ == "__main__":
    print(dump_json())
