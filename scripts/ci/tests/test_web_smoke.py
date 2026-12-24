"""deploy.sh web-smoke: the live website, read as a visitor after its deploy, against a local stub."""

from __future__ import annotations

from contextlib import ExitStack
import os
from pathlib import Path
import subprocess

from doc_shape import mapping, sequence
from http_stub import Response, Routes, serve
from lib import prod_smoke
import pytest
import yaml

CI = Path(__file__).parent.parent
WORKFLOW = CI.parent.parent / ".github/workflows/deploy-web.yml"
PAGES = prod_smoke.load_targets(CI / "lib/web-smoke-targets.toml")
SCRIPT = "/_next/static/chunks/main-abc.js"
CODE: Response = (200, {"Content-Type": "application/javascript"}, "1")


def _page(title: str | None) -> Response:
    body = f'<html><head>{title}</title></head><script src="{SCRIPT}" async></script></html>'
    return (200, {"Content-Type": "text/html"}, body)


def _site(**changed: Response) -> Routes:
    pages: Routes = {page.path: _page(page.html) for page in PAGES}
    return {**pages, SCRIPT: CODE, **{"/" + path: reply for path, reply in changed.items()}}


class _AnyQuery(dict[str, Response | list[Response]]):
    """Routes by path alone: the smoke adds a query so no cache answers."""

    def get(self, key: str, default: object = None) -> object:  # ty: ignore[incompatible-method-override] -- the stub only calls get(path, reply)
        return super().get(key.split("?")[0], default)


def _smoke(tmp_path: Path, site: Routes) -> tuple[int, str, str]:
    output = tmp_path / "output"
    output.write_text("")
    with ExitStack() as stack:
        web = stack.enter_context(serve(_AnyQuery(site)))
        proc = subprocess.run(
            ["bash", str(CI / "deploy.sh"), "web-smoke", "--retry-delay", "0"],
            env={
                **os.environ,
                "PROD_ORIGIN": web,
                "PROD_WEB_ORIGIN": web,
                "GITHUB_OUTPUT": str(output),
            },
            capture_output=True,
            text=True,
            check=False,
        )
    return proc.returncode, output.read_text(), proc.stdout + proc.stderr


def test_a_site_whose_pages_and_code_load_passes(tmp_path: Path) -> None:
    code, output, log = _smoke(tmp_path, _site())

    assert code == 0, log
    assert "verdict=pass" in output
    assert "?smoke=" in log, "a page read from a cache says nothing about the new version"


def test_a_page_whose_code_is_gone_fails_though_it_answers_200(tmp_path: Path) -> None:
    site = _site()
    del site[SCRIPT]

    code, output, _ = _smoke(tmp_path, site)

    assert code != 0
    assert "verdict=fail" in output
    assert SCRIPT in output


@pytest.mark.parametrize(
    "broken",
    [
        pytest.param((500, {}, "Internal Server Error"), id="an-error"),
        pytest.param(_page("<title>404"), id="another-page"),
    ],
)
def test_one_broken_page_fails(tmp_path: Path, broken: Response) -> None:
    code, output, _ = _smoke(tmp_path, _site(login=broken))

    assert code != 0
    assert "verdict=fail" in output
    assert "login" in output


def test_a_challenge_from_cloudflare_is_undecided_not_a_broken_site(tmp_path: Path) -> None:
    challenge: Response = (403, {"cf-mitigated": "challenge"}, "Just a moment...")

    code, output, _ = _smoke(tmp_path, dict.fromkeys(_site(), challenge))

    assert code != 0
    assert "verdict=error" in output


def test_the_deploy_reads_the_site_after_shipping_it_and_alerts_on_a_failure() -> None:
    job = mapping(mapping(yaml.safe_load(WORKFLOW.read_text())["jobs"])["deploy-production"])
    steps = [mapping(step) for step in sequence(job["steps"])]
    runs = [str(step.get("run", "")) for step in steps]
    shipped = next(i for i, run in enumerate(runs) if "wrangler deploy " in run)
    smoked = next(i for i, run in enumerate(runs) if "deploy.sh web-smoke" in run)
    alerted = next(i for i, run in enumerate(runs) if "deploy.sh notify" in run)

    assert shipped < smoked < alerted
    assert "steps.smoke.outcome == 'failure'" in str(steps[alerted]["if"])


def test_only_a_push_the_queue_verified_skips_booting_the_build() -> None:
    """The queue booted the same tree; a direct push has nobody else to do it."""
    workflows = WORKFLOW.parent
    build = mapping(
        mapping(yaml.safe_load((workflows / "web-build.yml").read_text())["jobs"])["cf-build"]
    )
    smoke = next(
        step
        for step in map(mapping, sequence(build["steps"]))
        if "smoke-worker.sh" in str(step.get("run", ""))
    )
    caller = mapping(
        mapping(yaml.safe_load((workflows / "ci.yml").read_text())["jobs"])["web-build"]
    )

    assert smoke["if"] == "${{ !inputs.queue_verified }}"
    assert mapping(caller["with"])["queue_verified"] == (
        "${{ needs.detect.outputs.tier == 'verified' }}"
    )
