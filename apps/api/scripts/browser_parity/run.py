"""Record real sites once, replay the same bytes to Chrome and other engines, and compare.

    python -m scripts.browser_parity.run --sites FILE --engine ours=/path --engine new=/path --out DIR

Chrome loads every recording twice: a site where Chrome disagrees with itself
is unstable and proves nothing about another engine, so it is left out. The
last engine is the candidate and the first the base: a site only the base
passes is a regression. Needs CHROMIUM_BIN, and mitmdump on PATH.
"""

import argparse
import asyncio
from collections.abc import AsyncIterator
import contextlib
from dataclasses import asdict
import json
import os
from pathlib import Path
import shutil
import socket
import sys
import tempfile
import time
from typing import Any, TypedDict, cast

import psutil

from scripts.browser_parity.cdp import CdpBrowser, await_endpoint, page_errors
from scripts.browser_parity.score import Failure, Page, causes, compare, is_site

HERE = Path(__file__).parent
CHROME = "chrome"
CHROME_AGAIN = "chrome-again"
#: Chrome's own downloads (extensions, models, components) would share the proxy with the page.
CHROME_QUIET_ARGS = (
    "--disable-background-networking",
    "--disable-component-update",
    "--disable-default-apps",
    "--disable-extensions",
    "--disable-sync",
    # A desktop's locked keyring would hold every request that reads cookies.
    "--password-store=basic",
    "--disable-features=OptimizationHints,OptimizationGuideModelDownloading,Translate",
)
VIEWPORT = "1280,720"
SETTLE_SECONDS = 6.0
RECORD_SETTLE_SECONDS = 10.0
LOAD_TIMEOUT_SECONDS = 75.0
TYPED_TEXT = "gaia"
#: The same engine flipped on 9 of 163 sites between two runs, both ways; this is above its net drift.
NOISE_SHARE = 0.03
_SNAPSHOT_JS = (HERE / "snapshot.js").read_text()
_READ_ACTIVE_JS = (
    "(() => { const e = document.activeElement; return e ? String(e.value || '') : ''; })()"
)
_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/{version}.0.0.0 Safari/537.36"
)


class Snapshot(TypedDict):
    """What snapshot.js returns."""

    text: str
    controls: list[str]
    inView: int
    hit: int
    typeAt: dict[str, float] | None


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


async def _stop(process: asyncio.subprocess.Process) -> None:
    if process.returncode is None:
        with contextlib.suppress(ProcessLookupError):
            process.terminate()
        try:
            await asyncio.wait_for(process.wait(), 5)
        except TimeoutError:
            process.kill()
            await process.wait()


@contextlib.asynccontextmanager
async def _proxy(args: list[str], ca_dir: Path) -> AsyncIterator[int]:
    port = _free_port()
    process = await asyncio.create_subprocess_exec(
        "mitmdump", "-q", "--listen-host", "127.0.0.1", "-p", str(port),
        "--set", f"confdir={ca_dir}", "--set", "connection_strategy=lazy", *args,
        stdout=asyncio.subprocess.DEVNULL,
    )  # fmt: skip
    try:
        for _ in range(150):
            with contextlib.suppress(OSError):
                _, writer = await asyncio.open_connection("127.0.0.1", port)
                writer.close()
                break
            await asyncio.sleep(0.1)
        else:
            raise RuntimeError("mitmdump never listened")
        yield port
    finally:
        await _stop(process)


@contextlib.asynccontextmanager
async def _engine(
    name: str, binary: str, proxy: int, ca: Path
) -> AsyncIterator[tuple[int, asyncio.subprocess.Process]]:
    port = _free_port()
    profile = tempfile.mkdtemp(prefix="parity-")
    env = dict(os.environ)
    if name in (CHROME, CHROME_AGAIN):
        argv = [
            binary, "--headless=new", "--no-sandbox", f"--remote-debugging-port={port}",
            f"--user-data-dir={profile}", "--no-first-run", f"--window-size={VIEWPORT}",
            f"--proxy-server=http://127.0.0.1:{proxy}", "--ignore-certificate-errors",
            f"--user-agent={os.environ['PARITY_UA']}",
            *CHROME_QUIET_ARGS,
        ]  # fmt: skip
    else:
        argv = [binary, "serve", "--port", str(port), "--stealth"]
        env |= {
            "OBSCURA_PROXY": f"http://127.0.0.1:{proxy}",
            "SSL_CERT_FILE": str(ca),
            "OBSCURA_SCRIPT_DEADLINE_MS": "60000",
        }
    process = await asyncio.create_subprocess_exec(
        *argv, env=env, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL
    )
    try:
        await await_endpoint(port)
        yield port, process
    finally:
        await _stop(process)
        shutil.rmtree(profile, ignore_errors=True)


def _tree_mb(pid: int) -> float:
    """Proportional memory of a process tree: RSS would count Chrome's shared pages once per process."""
    total = 0
    with contextlib.suppress(psutil.Error):
        root = psutil.Process(pid)
        for process in [root, *root.children(recursive=True)]:
            with contextlib.suppress(psutil.Error):
                total += process.memory_full_info().pss
    return total / 1e6


async def _watch_memory(pid: int, page: Page) -> None:
    while True:
        page.peak_mb = max(page.peak_mb, round(_tree_mb(pid), 1))
        await asyncio.sleep(0.25)


class ParityBrowser(CdpBrowser):
    """Loads a page and reads what a person could see and use on it."""

    async def visit(self, url: str, page: Page, settle: float) -> None:
        """Load url into page: its text and controls, and whether typing works."""
        events: list[dict[str, Any]] = []
        target = await self.call("Target.createTarget", events, url="about:blank")
        attached = await self.call(
            "Target.attachToTarget", events, targetId=target["targetId"], flatten=True
        )
        session = str(attached["sessionId"])
        for domain in ("Page.enable", "Runtime.enable"):
            await self.call(domain, events, session)
        started = time.monotonic()
        answer = await self.call("Page.navigate", events, session, url=url)
        if answer.get("errorText"):
            raise RuntimeError(f"navigation: {answer['errorText']}")
        await self.drain(settle, events)
        seen = cast(Snapshot, await self._evaluate(_SNAPSHOT_JS, events, session))
        page.seconds = round(time.monotonic() - started - settle, 2)
        page.errors = page_errors(events)
        page.text, page.controls = seen["text"], seen["controls"]
        page.in_view, page.hit = seen["inView"], seen["hit"]
        if seen["typeAt"]:
            page.typed = await self._type(seen["typeAt"], events, session)

    async def _evaluate(self, js: str, events: list[dict[str, Any]], session: str) -> object:
        reply = await self.call(
            "Runtime.evaluate", events, session, expression=js, returnByValue=True
        )
        if "exceptionDetails" in reply:
            details = reply["exceptionDetails"]
            raise RuntimeError(
                (details.get("exception") or {}).get("description") or details["text"]
            )
        return reply["result"].get("value")

    async def _type(self, at: dict[str, float], events: list[dict[str, Any]], session: str) -> bool:
        for kind in ("mousePressed", "mouseReleased"):
            await self.call(
                "Input.dispatchMouseEvent", events, session,
                type=kind, x=at["x"], y=at["y"], button="left", clickCount=1,
            )  # fmt: skip
        await self.drain(0.3, events)
        await self.call("Input.insertText", events, session, text=TYPED_TEXT)
        await self.drain(0.3, events)
        return TYPED_TEXT in str(await self._evaluate(_READ_ACTIVE_JS, events, session))


async def _load(
    name: str, binary: str, url: str, proxy: int, ca: Path, settle: float = SETTLE_SECONDS
) -> Page:
    page = Page()
    try:
        async with _engine(name, binary, proxy, ca) as (port, process):
            watch = asyncio.create_task(_watch_memory(process.pid, page))
            try:
                async with asyncio.timeout(LOAD_TIMEOUT_SECONDS), ParityBrowser(port) as browser:
                    await browser.visit(url, page, settle)
            finally:
                watch.cancel()
                if process.returncode is not None:
                    page.failure = f"engine exited {process.returncode}"
    except TimeoutError:
        page.failure = "timed out"
    except Exception as exc:
        page.failure = page.failure or f"{type(exc).__name__}: {exc}"[:200]
    return page


async def _site(url: str, engines: dict[str, str], chrome: str, ca_dir: Path) -> dict[str, Any]:
    ca = ca_dir / "mitmproxy-ca-cert.pem"
    with tempfile.TemporaryDirectory(prefix="parity-flow-") as work:
        flows = Path(work) / "site.flow"
        async with _proxy(["-w", str(flows)], ca_dir) as proxy:
            recorded = await _load(CHROME, chrome, url, proxy, ca, RECORD_SETTLE_SECONDS)
        if recorded.failure:
            return {"url": url, "status": "not recorded", "why": recorded.failure}
        pages: dict[str, Page] = {}
        for name, binary in {CHROME: chrome, CHROME_AGAIN: chrome, **engines}.items():
            serve = ["-s", str(HERE / "replay_addon.py"), "--set", f"parity_flows={flows}"]
            async with _proxy(serve, ca_dir) as proxy:
                pages[name] = await _load(name, binary, url, proxy, ca)
    reference = pages[CHROME]
    if not is_site(reference):
        return {"url": url, "status": "not a site", "why": reference.failure or "under 20 words"}
    noise = compare(pages[CHROME_AGAIN], reference)
    if noise.failures:
        return {"url": url, "status": "unstable", "why": ", ".join(noise.failures)}
    return {
        "url": url,
        "status": "compared",
        "chrome": {"seconds": reference.seconds, "peak_mb": reference.peak_mb},
        "engines": {
            name: {
                **asdict(compare(pages[name], reference)),
                "failure": pages[name].failure,
                "seconds": pages[name].seconds,
                "peak_mb": pages[name].peak_mb,
                "errors": [e for e in pages[name].errors if e not in reference.errors],
            }
            for name in engines
        },
    }


def regressed(results: list[dict[str, Any]]) -> bool:
    """Whether the candidate matches Chrome on clearly fewer sites than the base, beyond run-to-run noise."""
    compared = [r for r in results if r["status"] == "compared"]
    if not compared:
        return True
    names = list(compared[0]["engines"])
    base, candidate = (
        sum(not r["engines"][name]["failures"] for r in compared) for name in (names[0], names[-1])
    )
    return candidate < base - len(compared) * NOISE_SHARE


def _median(values: list[float]) -> float:
    return sorted(values)[len(values) // 2] if values else 0.0


def report(results: list[dict[str, Any]]) -> str:
    """Render the comparison as Markdown."""
    compared = [r for r in results if r["status"] == "compared"]
    left_out: dict[str, int] = {}
    for r in results:
        if r["status"] != "compared":
            left_out[r["status"]] = left_out.get(r["status"], 0) + 1
    lines = [
        f"{len(compared)} of {len(results)} sites compared; left out: {left_out or 'none'}",
        "",
    ]
    if not compared:
        return "\n".join(lines)
    names = list(compared[0]["engines"])
    lines += [
        "| engine | matches Chrome | " + " | ".join(Failure) + " | median s | median MB |",
        "|" + "---|" * (len(Failure) + 4),
    ]
    for name in names:
        rows = [r["engines"][name] for r in compared]
        good = sum(not row["failures"] for row in rows)
        counts = " | ".join(str(sum(f in row["failures"] for row in rows)) for f in Failure)
        lines.append(
            f"| {name} | {good}/{len(rows)} ({good / len(rows):.1%}) | {counts} "
            f"| {_median([r['seconds'] for r in rows])} | {_median([r['peak_mb'] for r in rows])} |"
        )
    chrome = [r["chrome"] for r in compared]
    blanks = " | " * len(Failure)
    lines.append(
        f"| chrome | reference {blanks}| {_median([c['seconds'] for c in chrome])} "
        f"| {_median([c['peak_mb'] for c in chrome])} |"
    )
    base, candidate = names[0], names[-1]
    failing = {
        r["url"]: r["engines"][candidate]["errors"]
        + ([r["engines"][candidate]["failure"]] if r["engines"][candidate]["failure"] else [])
        for r in compared
        if r["engines"][candidate]["failures"]
    }
    lines += ["", f"### Causes on sites {candidate} fails", ""]
    lines += [
        f"- {len(on)} sites: `{shape}` ({', '.join(on[:4])})" for shape, on in causes(failing)[:40]
    ]
    silent = [url for url, errors in failing.items() if not errors]
    lines.append(f"- {len(silent)} sites with no error of its own: {', '.join(silent[:30])}")
    regressions = [
        r["url"] for r in compared
        if r["engines"][candidate]["failures"] and not r["engines"][base]["failures"]
    ]  # fmt: skip
    if base != candidate:
        fixed = sum(
            bool(r["engines"][base]["failures"]) and not r["engines"][candidate]["failures"]
            for r in compared
        )
        lines += [
            "",
            f"### {candidate} against {base}: {fixed} sites fixed, {len(regressions)} broken",
            "",
        ]
        lines += [f"- {url}" for url in regressions]
    return "\n".join(lines)


async def main() -> int:
    """Run the comparison, or merge the results of earlier shards and fail on a regression."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sites", type=Path)
    parser.add_argument("--engine", action="append", default=[], metavar="NAME=PATH")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--shard", default="0/1", help="this shard / number of shards")
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--merge", type=Path, nargs="*", help="result files to report on together")
    args = parser.parse_args()
    if args.merge:
        merged = [json.loads(line) for f in args.merge for line in f.read_text().splitlines()]
        text = report(merged)
        args.out.write_text(text + "\n")
        print(text)
        return int(regressed(merged))
    engines = dict(e.split("=", 1) for e in args.engine)
    index, count = (int(n) for n in args.shard.split("/"))
    urls = [u for u in args.sites.read_text().split() if u][index::count]
    slots = asyncio.Semaphore(args.jobs)
    ca_dir = Path(tempfile.mkdtemp(prefix="parity-ca-"))
    async with _proxy([], ca_dir):
        pass  # the first start writes the CA every later proxy shares
    results: list[dict[str, Any]] = []
    with args.out.open("w") as out:

        async def one(url: str) -> None:
            async with slots:
                try:
                    result = await _site(url, engines, os.environ["CHROMIUM_BIN"], ca_dir)
                except Exception as exc:
                    result = {
                        "url": url,
                        "status": "harness error",
                        "why": f"{type(exc).__name__}: {exc}",
                    }
            results.append(result)
            out.write(json.dumps(result) + "\n")
            out.flush()
            verdicts = {n: e["failures"] or "ok" for n, e in result.get("engines", {}).items()}
            print(url, result["status"], verdicts or result.get("why"), flush=True)

        await asyncio.gather(*(one(url) for url in urls))
    print(report(results))
    return 0


if __name__ == "__main__":
    if "PARITY_UA" not in os.environ:
        os.environ["PARITY_UA"] = _UA.format(version=os.environ.get("CHROME_MAJOR", "146"))
    sys.exit(asyncio.run(main()))
