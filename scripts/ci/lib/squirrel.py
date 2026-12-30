"""Choose the pages squirrelscan audits after a deploy and hold its findings to a baseline.

pages   lists every sitemap URL.
ratchet reads the finished crawl from squirrel's own database, one finding per page,
        check and item, and fails on any finding the baseline does not list. It also
        holds every category score to its baseline and, with --tighten, rewrites the
        baseline without what it fixed.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from collections.abc import Callable, Iterable
from contextlib import closing
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
from typing import TypedDict, override
import urllib.parse

# python -I leaves scripts/ci off sys.path; the sitemap reader is shared.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.seo_audit import LOCALE_PREFIX as SITE_LOCALE, Site, sitemap_urls

REPO_ROOT = Path(__file__).resolve().parents[3]
FINDING_STATUSES = ("fail", "warn")
SCORE_PREFIX = "score:"
PERFECT_SCORE = 100
SITE_WIDE = "*"
ALERT_RULES = 4
ALERT_EXAMPLES = 3
CJK_LOCALES = ("ja", "ko")
CJK_LENGTH_RULES = frozenset(
    {"content/word-count", "content/keyword-stuffing", "core/meta-title", "core/meta-description"}
)
# A cron field (*/15) or a run of them (0 2 * * *): squirrel reads the asterisks as markdown.
CRON_SYNTAX = re.compile(r"\*/\d|\d \d+ \*|\* \* \*")
# Next.js content-hashes every build asset: /_next/static/chunks/2o_wf2t990r7t.css.
BUILD_ASSET = re.compile(r"(/_next/static/(?:chunks|media|css)/)[^/\s\"]+?(\.[a-z0-9]+)\b")
BUILD_ID = re.compile(r"/_next/static/(?!chunks/|media/|css/)[^/\s\"]+/")
# An item naming a build asset (a CSS chunk, a source map) is one finding however many
# pages load it: keyed per page, two such checks were 8,800 of 10,400 baseline lines.
BUILD_PATH = re.compile(r"/_next/")
# React's useId values move whenever the component tree above them does.
REACT_ID = re.compile(r"react-aria-[\w-]+")
# Listing pages with no sitemap page under them, kept short on purpose (#1701 shortened their intros).
SHORT_PAGES = frozenset({"/download", "/contact"})
MARKETPLACE_PAGE = re.compile(r"^/marketplace/[^/]+$")
# The marketplace A to Z list, one page of it: /marketplace/page/7.
MARKETPLACE_LIST_PAGE = re.compile(r"^/marketplace/page/\d+$")
WIKI_LINK = re.compile(r"^\[\[[^\[\]'\"]+\]\]$")
# One integration's page; the paginated hub (/marketplace/page/N) is ours and stays checked.
# Pages whose first viewport holds fewer than three images, so squirrel's first-three
# lazy-above-fold rule reaches ones far below it: a combo, glossary term, persona,
# integration or blog post (one segment under its hub), and three standalone pages.
LAZY_BELOW_FOLD_PAGES = re.compile(
    r"^/(?:automate|learn|for|marketplace|blog)/[^/]+$|^/(?:pricing|inbox-zero-ai|ai-chief-of-staff)$"
)
# Images that sit below the first viewport on every page that renders them: the closing
# section's wallpaper, the use cases' publish-a-workflow banner, and /brand's wordmarks.
# Matched on the unquoted item: Next serves /_next/image?url=%2Fimages..., Cloudflare
# /cdn-cgi/image/<options>/images...
LAZY_BELOW_FOLD_IMAGES = re.compile(
    r"/images/wallpapers/(?:creation_of_adam|blueprint)\.|/brand/gaia_wordmark_"
)
# The checks an integration page fails on its tools' synced docs, not on our copy.
SYNCED_DOC_RULES = frozenset(
    {
        "content/placeholder-contact",
        "content/placeholder-text",
        "content/keyword-stuffing",
    }
)
# Of the size checks, only the one that counts the synced tool rows; the page shell's stay checked.
SYNCED_DOC_CHECKS = frozenset({"perf/dom-size/dom-max-children"})
BASELINE_HEADER = """\
# squirrelscan's findings, which `scripts/ci/smoke-web.sh` holds to this file:
# `<page path>\\t<rule id>/<check>[\\t<item>]`, one per line, `*` as the page of a
# site-wide finding, and `score:<category>=<score>` the lowest score a category
# below 100 may fall to. It is the full crawl's, on https://heygaia.io (`squirrel`,
# after every deploy and nightly).
#
# Generated, never hand-edited: a crawl rewrites it (SMOKE_SQUIRREL_UPDATE=1).
# A finding not listed fails; a crawl that fixed one opens the PR that drops its line.
"""


class Item(TypedDict, total=False):
    """One item of a squirrel check result: what on the page the check names."""

    id: str
    label: str
    snippet: str


@dataclass(frozen=True, order=True)
class Finding:
    """One finding: the page it is on (or SITE_WIDE), the rule's check and the item it names."""

    page: str
    check: str
    item: str = ""

    @property
    def rule(self) -> str:
        return self.check.rsplit("/", 1)[0]

    def line(self) -> str:
        return "\t".join(field for field in (self.page, self.check, self.item) if field)

    @override
    def __str__(self) -> str:
        return f"{self.page} {self.check}" + (f" [{self.item}]" if self.item else "")


@dataclass(frozen=True)
class Observed:
    """A finding as one page's check reported it; page stays that page when the finding is site-wide."""

    finding: Finding
    item: Item
    page: str


@dataclass(frozen=True)
class Ignore:
    """A finding squirrel reports that is not one: the predicate, why, and what showed it."""

    reason: str
    evidence: str
    applies: Callable[[Observed, frozenset[str]], bool]


def _cjk_length(seen: Observed, _pages: frozenset[str]) -> bool:
    page = seen.finding.page
    on_cjk = any(page == f"/{loc}" or page.startswith(f"/{loc}/") for loc in CJK_LOCALES)
    return on_cjk and seen.finding.rule in CJK_LENGTH_RULES


def _wiki_link_text(seen: Observed, _pages: frozenset[str]) -> bool:
    snippet = seen.item.get("snippet", "")
    return seen.finding.rule == "content/placeholder-text" and bool(WIKI_LINK.match(snippet))


def _cron_as_markdown(seen: Observed, _pages: frozenset[str]) -> bool:
    label = seen.item.get("label", "")
    emphasis = "(markdown-emphasis)" in label and bool(CRON_SYNTAX.search(label))
    return seen.finding.rule == "content/unrendered-markup" and emphasis


def _synced_tool_docs(seen: Observed, _pages: frozenset[str]) -> bool:
    page = SITE_LOCALE.sub("", seen.finding.page)
    synced = seen.finding.rule in SYNCED_DOC_RULES or seen.finding.check in SYNCED_DOC_CHECKS
    return synced and bool(MARKETPLACE_PAGE.match(page))


def _hub_word_count(seen: Observed, pages: frozenset[str]) -> bool:
    page = seen.finding.page
    index = page != "/" and any(other.startswith(f"{page}/") for other in pages)
    bare = SITE_LOCALE.sub("", page)
    listing = bare in SHORT_PAGES or bool(MARKETPLACE_LIST_PAGE.match(bare))
    return seen.finding.rule == "content/word-count" and (index or listing)


def _lazy_below_fold(seen: Observed, _pages: frozenset[str]) -> bool:
    page = SITE_LOCALE.sub("", seen.page) or "/"
    below = LAZY_BELOW_FOLD_PAGES.match(page) or LAZY_BELOW_FOLD_IMAGES.search(
        urllib.parse.unquote(seen.finding.item)
    )
    return seen.finding.rule == "perf/lazy-above-fold" and bool(below)


# Only squirrel's own bugs, and one design decision: everything else is a finding.
IGNORED = (
    Ignore(
        "squirrel measures Japanese and Korean by Latin rules: words by spaces, lengths in "
        "characters, so CJK prose reads thin, a Latin product name in it as stuffing, and a "
        "title or description too short",
        "/ja/compare/asana has 2,726 CJK characters, reported as 107 words and 'asana' at "
        "16.9%; '2026年版 Any.do 最良の代替 | GAIA' reported as a 26-character title, too short; "
        "its 120-character description minimum overflows a CJK snippet, which shows ~70-80 "
        "characters on mobile and ~90-120 on desktop (sungrove.co.jp, xserver.ne.jp, 2025), "
        "where ours run 70-129 (ja median 82, ko median 87)",
        _cjk_length,
    ),
    Ignore(
        "[[...]] in copy is the wiki-link syntax the glossary and comparisons describe, not an "
        "unrendered template",
        "/compare/obsidian quotes [[wiki links]]; /alternative-to/roam-research quotes [[bracket]]",
        _wiki_link_text,
    ),
    Ignore(
        "a cron expression's asterisks read as markdown emphasis",
        "/learn/cron-job: 'example (*/15 in the minute field means every 15 minutes). Common "
        "examples: 0 2 *' reported as unrendered markdown-emphasis",
        _cron_as_markdown,
    ),
    Ignore(
        "an integration page shows its tools' documentation as the API syncs it from the "
        "provider (Composio), sample addresses and the tool names they repeat included, one row "
        "per tool; its text and size change with no deploy of ours, so no baseline can pin them",
        "/marketplace/googlesheets gained jane@example.com and john@example.com from its "
        "Composio tool docs between two crawls on 2026-11-12, with no commit in between; "
        "/marketplace/linear's keyword-stuffing item flipped from 'issue' to 'linear' between "
        "two CI runs on 2026-11-15, /marketplace/twitter's [social] appeared on a CI-only change, "
        "and /marketplace/gmail's dom-max-children read fixed, then new, on two runs of one commit",
        _synced_tool_docs,
    ),
    Ignore(
        "founder's decision, not a squirrel bug: hub indexes (a page other pages sit under: "
        "/marketplace, /blog, /use-cases, /compare, /ja/for), the /download and /contact "
        "listings, and the paginated A to Z list /marketplace/page/N are short by design",
        "/ja/for 49 words, /contact 59, /marketplace 178, /blog 188, /download 193; #1701 "
        "shortened their intros on purpose; the founder approved /marketplace/page/N on 2026-12-30",
        _hub_word_count,
    ),
    Ignore(
        "squirrel's lazy-above-fold rule takes the first three visible <img> in DOM order as "
        "above the fold, with no layout; on these pages and for these images the ones it "
        "names are below the first viewport, where lazy is right and eager would spend "
        "bandwidth on the LCP's competition",
        "squirrelscan 0.0.133 rule source: first 3 <img> outside aria-hidden/hidden/inert/"
        "footer, flagged when loading=lazy. Rendered top of the first lazy image it names on "
        "the production build at 1440x900 / 390x844 (Playwright, 2026-11-15): "
        "/automate/asana-zoom 3005/5440, /learn/api-integration 2485/4283, "
        "/de/for/adhd-professionals 2432/4412, /marketplace/code-interpreter-mcp-developer "
        "2204/3191 (its hero icon is eager), /blog/how-tool-calling-works 1845/2175 (its "
        "cover is priority), /pricing 1474/1833, /ai-chief-of-staff 1241/1337, "
        "/inbox-zero-ai 1260/1374; the closing wallpaper at least 940/1124 "
        "(/marketplace/page/2), the publish banner 1361/2459 (/use-cases/rent-reminder), "
        "/brand's wordmark 1468/1672",
        _lazy_below_fold,
    ),
)


def _ignored(seen: Observed, pages: frozenset[str]) -> bool:
    return any(rule.applies(seen, pages) for rule in IGNORED)


def _path(url: str, site: str) -> str:
    return (url[len(site) :] or "/") if url.startswith(site) else url


def _stable(item_id: str, site: str) -> str:
    """Strip what changes between builds from an item id, and the site's own origin."""
    item_id = BUILD_ASSET.sub(r"\1*\2", item_id.replace(site, ""))
    return " ".join(REACT_ID.sub("react-aria-*", BUILD_ID.sub("/_next/static/*/", item_id)).split())


@dataclass(frozen=True)
class Crawl:
    pages: frozenset[str]
    findings: frozenset[Finding]


def _items(raw: str | None) -> list[Item]:
    return list(json.loads(raw)) if raw else []


def _observe(
    row: tuple[str, str, str, str, str | None, str | None], site: str, crawled: frozenset[str]
) -> Iterable[Observed]:
    page_url, rule, check, message, raw_items, raw_pages = row
    name, items = f"{rule}/{check}", _items(raw_items)
    if page_url:
        page = _path(page_url, site)
        for item in items:
            named = "" if item["id"] == page_url else _stable(item["id"], site)
            where = SITE_WIDE if BUILD_PATH.search(named) else page
            yield Observed(Finding(where, name, named), item, page)
        if not items:
            yield Observed(Finding(page, name), Item(label=message), page)
        return
    for item in items:
        if item["id"] in crawled:
            path = _path(item["id"], site)
            yield Observed(Finding(path, name), item, path)
        else:
            yield Observed(Finding(SITE_WIDE, name, _stable(item["id"], site)), item, SITE_WIDE)
    listed = json.loads(raw_pages) if raw_pages else []
    if not items:
        for url in listed or [""]:
            path = _path(url, site) if url else SITE_WIDE
            yield Observed(Finding(path, name), Item(label=message), path)


def project_db(home: Path) -> Path:
    """Find the one project database squirrel wrote under the HOME it ran with."""
    found = sorted(home.glob(".squirrel/projects/*/project.db"))
    if len(found) != 1:
        raise SystemExit(f"squirrel: expected one project database under {home}, found {found}")
    return found[0]


def read_crawl(db: Path, site: str) -> Crawl:
    """Read the one crawl in squirrel's project database as findings, the ignored ones dropped."""
    with closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True)) as con:
        crawls = [row[0] for row in con.execute("SELECT id FROM crawls")]
        if len(crawls) != 1:
            raise SystemExit(f"squirrel: expected one crawl in {db}, found {len(crawls)}")
        crawled = frozenset(
            u for (u,) in con.execute("SELECT url FROM pages WHERE crawl_id = ?", crawls)
        )
        rows = con.execute(
            "SELECT page_url, rule_id, check_name, message, items, pages FROM rule_results"
            " WHERE crawl_id = ? AND status IN (?, ?)",
            (*crawls, *FINDING_STATUSES),
        ).fetchall()
    paths = frozenset(_path(u, site) for u in crawled)
    seen = (o for row in rows for o in _observe(row, site, crawled))
    kept = (o.finding for o in seen if not _ignored(o, paths))
    return Crawl(paths, frozenset(kept))


class _Category(TypedDict):
    name: str
    score: int


class _Score(TypedDict):
    categories: list[_Category]


class Report(TypedDict):
    """The part of squirrel's --format json report the ratchet reads."""

    score: _Score


def category_scores(report: Report) -> dict[str, int]:
    """Return each category's score, keyed as the baseline names it."""
    return {f"{SCORE_PREFIX}{c['name']}": c["score"] for c in report["score"]["categories"]}


@dataclass(frozen=True)
class Baseline:
    findings: frozenset[Finding]
    scores: dict[str, int]


def read_baseline(path: Path) -> Baseline:
    findings: set[Finding] = set()
    scores: dict[str, int] = {}
    for number, line in enumerate(path.read_text().splitlines(), 1):
        if not line.strip() or line.startswith("#"):
            continue
        if line.startswith(SCORE_PREFIX):
            key, _, value = line.partition("=")
            if not value.isdigit():
                raise SystemExit(
                    f"{path}:{number}: expected `score:<category>=<score>`, got {line!r}"
                )
            scores[key] = int(value)
            continue
        fields = line.split("\t")
        if len(fields) not in (2, 3):
            raise SystemExit(
                f"{path}:{number}: expected `<page>\\t<rule>/<check>[\\t<item>]`, got {line!r}"
            )
        findings.add(Finding(*fields))
    return Baseline(frozenset(findings), scores)


def write_baseline(path: Path, baseline: Baseline) -> None:
    scores = [f"{k}={v}" for k, v in sorted(baseline.scores.items()) if v < PERFECT_SCORE]
    lines = scores + [f.line() for f in sorted(baseline.findings)]
    path.write_text(BASELINE_HEADER + "\n" + "\n".join(lines) + "\n")


# (category, baseline score, crawled score)
ScoreChange = tuple[str, int, int]


@dataclass(frozen=True)
class Verdict:
    new: list[Finding]
    fixed: list[Finding]
    dropped: list[ScoreChange]
    raised: list[ScoreChange]


def judge(crawl: Crawl, scores: dict[str, int], baseline: Baseline) -> Verdict:
    """Compare a full crawl with the baseline: a page no longer in the sitemap loses its lines too."""
    dropped: list[ScoreChange] = []
    raised: list[ScoreChange] = []
    for key in sorted(scores.keys() | baseline.scores.keys()):
        now = scores.get(key, PERFECT_SCORE)
        allowed = baseline.scores.get(key, PERFECT_SCORE)
        if now != allowed:
            (dropped if now < allowed else raised).append((key[len(SCORE_PREFIX) :], allowed, now))
    return Verdict(
        sorted(crawl.findings - baseline.findings),
        sorted(baseline.findings - crawl.findings),
        dropped,
        raised,
    )


def tightened(baseline: Baseline, verdict: Verdict) -> Baseline:
    scores = dict(baseline.scores) | {f"{SCORE_PREFIX}{c}": now for c, _, now in verdict.raised}
    return Baseline(baseline.findings - set(verdict.fixed), scores)


def alert_message(verdict: Verdict, site: str) -> str:
    """Render a red full crawl as a few short lines: what dropped and the new findings by rule."""
    by_rule: dict[str, list[Finding]] = defaultdict(list)
    for finding in verdict.new:
        by_rule[finding.check].append(finding)
    host = urllib.parse.urlparse(site).netloc
    parts = []
    if verdict.dropped:
        parts.append(f"{len(verdict.dropped)} categories dropped")
    if verdict.new:
        parts.append(f"{len(verdict.new)} new findings")
    lines = [f"🔴 **SEO crawl of {host}**: {', '.join(parts)}"]
    if verdict.dropped:
        lines.append(
            "Scores: " + ", ".join(f"{c} {old} -> {new}" for c, old, new in verdict.dropped)
        )
    ranked = sorted(by_rule.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    for check, found in ranked[:ALERT_RULES]:
        examples = ", ".join(sorted({f.page for f in found})[:ALERT_EXAMPLES])
        lines.append(f"`{check}` +{len(found)}: {examples}")
    if len(ranked) > ALERT_RULES:
        rest = sum(len(found) for _, found in ranked[ALERT_RULES:])
        lines.append(f"…and {rest} more in {len(ranked) - ALERT_RULES} other rules")
    return "\n".join(lines)


def _annotated(path: Path) -> Path:
    resolved = path.resolve()
    return resolved.relative_to(REPO_ROOT) if resolved.is_relative_to(REPO_ROOT) else resolved


def _write_output(path: Path, name: str, value: str) -> None:
    with path.open("a") as out:
        out.write(f"{name}<<SQUIRREL_EOF\n{value}\nSQUIRREL_EOF\n")


def _check_coverage(crawl: Crawl, pages_file: Path, site: str) -> None:
    """Fail unless the crawl audited at least every listed page."""
    listed = frozenset(_path(u, site) for u in pages_file.read_text().split())
    missing = sorted(listed - crawl.pages)
    if missing:
        raise SystemExit(
            f"squirrel: audited {len(crawl.pages)} pages, not the {len(listed)} listed "
            f"(missing {missing[:5]})"
        )


def _report(verdict: Verdict, annotated: Path) -> bool:
    """Print the verdict as annotations; return whether it fails the run."""
    for finding in verdict.new:
        print(f"::error file={annotated}::squirrel: new finding {finding}")
    for category, old, new in verdict.dropped:
        print(f"::error file={annotated}::squirrel: {category} scored {new}, baseline {old}")
    for finding in verdict.fixed:
        print(f"squirrel: fixed, drop it from the baseline: {finding}")
    for category, old, new in verdict.raised:
        print(f"squirrel: {category} rose to {new}, baseline {old}")
    return bool(verdict.new or verdict.dropped)


def cmd_ratchet(args: argparse.Namespace) -> int:
    site = args.site.rstrip("/")
    crawl = read_crawl(project_db(args.home), site)
    _check_coverage(crawl, args.pages, site)
    scores = category_scores(json.loads(args.report.read_text()))
    if not args.baseline.exists() and not args.update:
        raise SystemExit(
            f"squirrel: no baseline at {args.baseline}; record one with SMOKE_SQUIRREL_UPDATE=1"
        )
    baseline = read_baseline(args.baseline) if args.baseline.exists() else Baseline(frozenset(), {})
    if args.update:
        write_baseline(args.baseline, Baseline(crawl.findings, scores))
        print(
            f"squirrel: recorded {len(crawl.findings)} findings on {len(crawl.pages)} pages in {args.baseline}"
        )
        return 0
    verdict = judge(crawl, scores, baseline)
    failed = _report(verdict, _annotated(args.baseline))
    if args.tighten and (verdict.fixed or verdict.raised):
        write_baseline(args.baseline, tightened(baseline, verdict))
        print(
            f"squirrel: tightened {args.baseline} ({len(verdict.fixed)} fixed, {len(verdict.raised)} raised)"
        )
    if failed and args.github_output and (verdict.new or verdict.dropped):
        _write_output(args.github_output, "alert", alert_message(verdict, site))
    summary = (
        f"{len(crawl.findings)} findings on {len(crawl.pages)} pages: {len(verdict.new)} new, "
        f"{len(verdict.dropped)} scores dropped, {len(verdict.fixed)} fixed, {len(verdict.raised)} raised"
    )
    print(f"squirrel: {'FAIL' if failed else 'OK'} ({summary})")
    return int(failed)


def cmd_pages(args: argparse.Namespace) -> int:
    site = args.site.rstrip("/")
    urls = sitemap_urls(Site(site, site), None)
    args.out.write_text("\n".join(sorted(set(urls))) + "\n")
    print(f"squirrel: {len(set(urls))} sitemap pages to audit")
    return 0


def main() -> int:
    # squirrel's binary leaves the stdout it shares with us O_NONBLOCK, so a long verdict
    # died mid-print with BlockingIOError (master run 43763653900).
    os.set_blocking(sys.stdout.fileno(), True)
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    pages = sub.add_parser("pages", help="list the pages to audit")
    pages.add_argument("--site", required=True, help="the origin the pages name")
    pages.add_argument("--out", type=Path, required=True)
    pages.set_defaults(run=cmd_pages)
    ratchet = sub.add_parser("ratchet", help="compare a finished crawl with the baseline")
    ratchet.add_argument("--site", required=True)
    ratchet.add_argument("--home", type=Path, required=True, help="the HOME squirrel ran under")
    ratchet.add_argument("--report", type=Path, required=True, help="the --format json report")
    ratchet.add_argument("--pages", type=Path, required=True, help="the pages the crawl was given")
    ratchet.add_argument("--baseline", type=Path, required=True)
    ratchet.add_argument("--update", action="store_true", help="record the crawl as the baseline")
    ratchet.add_argument(
        "--tighten", action="store_true", help="drop fixed findings from the baseline"
    )
    ratchet.add_argument("--github-output", type=Path, help="write the alert message here")
    ratchet.set_defaults(run=cmd_ratchet)
    args = parser.parse_args()
    return int(args.run(args))


if __name__ == "__main__":
    sys.exit(main())
