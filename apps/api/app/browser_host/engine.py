"""One running browser engine: its process, its root CDP connection, and how it fails.

An engine is launched whole or not at all. It fails one of three ways: its
process exits, its root connection drops, or it stops answering on that
connection, which no page's work can hold up. The host keeps one engine taking
new sessions and lets a recycled one drain beside it, so each knows only itself.
"""

from __future__ import annotations

import asyncio
import base64
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import shutil
import tempfile

from cryptography import x509
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from playwright.sync_api import sync_playwright

from app.browser_host.cdp_mux import CDP_HANDSHAKE_TIMEOUT_SECONDS, CdpMux, cdp_call
from app.browser_host.egress_proxy import EGRESS_PROXY_VARIABLE
from app.browser_host.google_chrome import install_google_chrome
from app.browser_host.obscura_launch import launch_obscura
from app.browser_host.process import (
    EngineLaunchError,
    ProcessSampler,
    process_tree_memory_mb,
    spawn_engine,
    stop_process,
    until_published,
)
from app.browser_host.sharp_windows import screens_switch
from app.config.browser_host_settings import browser_host_settings
from app.constants.ad_hosts import AD_HOSTS
from app.constants.browser import (
    BROWSER_FIT_FIXED_SCALE,
    BROWSER_HOST_LIVENESS_TIMEOUT_SECONDS,
    BROWSER_SHARED_MEMORY_DIR,
    BROWSER_SHARED_MEMORY_MIN_MB,
    BROWSER_VIEWPORT_HEIGHT,
    BROWSER_VIEWPORT_WIDTH,
    BrowserEngine,
    EngineExit,
)
from app.constants.chromium_args import CHROMIUM_DEFAULT_ARGS, CHROMIUM_DISABLED_FEATURES
from app.constants.desktop_chromium import (
    DESKTOP_ARGS,
    DESKTOP_DISABLED_FEATURES,
    DESKTOP_ENV,
    DESKTOP_SCREEN,
    DESKTOP_TOOLBAR_HEIGHT,
    DESKTOP_UNSUPPRESSED_DEFAULT_ARGS,
)
from app.constants.fortress import (
    FORTRESS_IMAGE,
    FORTRESS_IMAGE_BIN,
    FORTRESS_PERSONA_ARGS,
    FORTRESS_UNSUPPRESSED_DEFAULT_ARGS,
)
from app.constants.log_tags import LogTag
from shared.py.wide_events import log

# Flags beyond CHROMIUM_DEFAULT_ARGS. --no-sandbox is a deliberate gap:
# the renderer sandbox needs unprivileged user namespaces the container lacks.
# Compensating controls: browser-only network island, per-context download deny, http(s)-only proxy.
_HOST_EXTRA_ARGS: tuple[str, ...] = ("--no-sandbox",)
# Puts what Chromium's processes share in the temp directory, a disk, instead of BROWSER_SHARED_MEMORY_DIR.
_SHARE_ON_DISK = "--disable-dev-shm-usage"
# Playwright names the shell binary per platform: headless_shell on Linux,
# chrome-headless-shell on macOS, .exe on Windows.
_HEADLESS_SHELL_BINARIES = ("headless_shell", "chrome-headless-shell", "headless_shell.exe")
# How a headless build names itself in its User-Agent ("HeadlessChrome/153.0.0.0").
_HEADLESS_MARKER = "HeadlessChrome/"
# Per-renderer V8 heap ceiling: one runaway page must not OOM every other user's session.
_JS_HEAP_MB = 512
# A wedged engine stays alive and silent, so its root connection is asked on a
# timer; this many unanswered asks in a row is a dead engine, not a busy one.
_LIVENESS_PROBE_INTERVAL_SECONDS = 15.0
_LIVENESS_STRIKES = 2
# Production's container has no session bus; a CI box or desktop hands its own one down.
_SESSION_BUS_VARIABLE = "DBUS_SESSION_BUS_ADDRESS"
# Where the Fortress binary reads its license; it is passed only from browser_host_settings.
_FORTRESS_LICENSE_VARIABLE = "TILION_LICENSE_KEY"
# Chromium bypasses its proxy for loopback unless told not to: every request goes through it.
_PROXY_EVERYTHING = "<-loopback>"
# WebRTC's UDP would otherwise reach STUN servers directly and show sites the host's own address.
_WEBRTC_PROXIED_ONLY = "disable_non_proxied_udp"


def _headless_shell_beside(chromium: Path) -> Path | None:
    """Playwright's headless-shell build for the same revision, if it is installed."""
    for parent in chromium.parents:
        if not parent.name.startswith("chromium-"):
            continue
        shell_root = (
            parent.parent / f"chromium_headless_shell-{parent.name.removeprefix('chromium-')}"
        )
        if not shell_root.is_dir():
            return None
        for name in _HEADLESS_SHELL_BINARIES:
            found = next((p for p in shell_root.rglob(name) if p.is_file()), None)
            if found is not None:
                return found
        return None
    return None


@dataclass(frozen=True)
class ChromiumBinary:
    """The Chromium build every launch runs, and whether it is Fortress, which owns its fingerprint."""

    path: str
    #: Fortress spoofs in C++ with one pinned persona: GAIA adds no fingerprint of its own.
    fortress: bool
    #: An unmodified Chromium launched to look like a Linux desktop (constants/desktop_chromium.py).
    desktop: bool = False

    @property
    def shell(self) -> bool:
        """Whether it is the light build without a browser's own interface."""
        return Path(self.path).name in _HEADLESS_SHELL_BINARIES

    @property
    def has_screens(self) -> bool:
        """Whether its windows can move to a finer screen: the shell stops drawing one that did."""
        return not self.shell and not self.fortress

    @property
    def window_height(self) -> int:
        """How tall a window is: a desktop's has its toolbar above the page."""
        return BROWSER_VIEWPORT_HEIGHT + (DESKTOP_TOOLBAR_HEIGHT if self.desktop else 0)


def resolve_chromium_binary() -> ChromiumBinary:
    """Resolve the browser binary: Google Chrome when asked for, CHROMIUM_BIN, else gaia-fortress's Fortress when on, else Playwright's shell.

    The shell build drops the browser-UI layer (three contexts: 702 MB versus
    1419 MB). Playwright's resolver is sync-only, so call this in a worker thread.
    """
    if browser_host_settings.BROWSER_HOST_GOOGLE_CHROME:
        return ChromiumBinary(path=str(install_google_chrome()), fortress=False, desktop=True)
    fortress = browser_host_settings.BROWSER_HOST_FORTRESS
    if browser_host_settings.CHROMIUM_BIN:
        configured = Path(browser_host_settings.CHROMIUM_BIN)
        if not configured.is_file():
            raise RuntimeError(f"the Chromium binary is not a file: {configured}")
        return ChromiumBinary(
            path=str(configured),
            fortress=fortress,
            desktop=browser_host_settings.BROWSER_HOST_DESKTOP,
        )
    if fortress:
        if not Path(FORTRESS_IMAGE_BIN).is_file():
            raise RuntimeError(
                f"BROWSER_HOST_FORTRESS is on but {FORTRESS_IMAGE_BIN} is missing: run this host "
                f"on {FORTRESS_IMAGE} (the gaia image ships no Fortress) or set CHROMIUM_BIN"
            )
        return ChromiumBinary(path=FORTRESS_IMAGE_BIN, fortress=True)
    with sync_playwright() as p:
        full = Path(p.chromium.executable_path)
    shell = _headless_shell_beside(full)
    return ChromiumBinary(path=str(shell or full), fortress=False)


def spki_pin(pem_path: str) -> str:
    """Return a PEM certificate's SPKI pin as Chrome reads one: base64 of its key's SHA-256."""
    certificate = x509.load_pem_x509_certificate(Path(pem_path).read_bytes())
    key = certificate.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
    return base64.b64encode(hashlib.sha256(key).digest()).decode()


def _ad_host_patterns() -> list[str]:
    return [pattern for host in AD_HOSTS for pattern in (host, f"*.{host}")]


def proxy_bypass_list() -> str:
    """Return what Chromium reaches without its proxy: ad hosts alone, which then meet the host rules' refusal.

    A proxy is handed names unresolved, so through it an ad host would load.
    """
    return ";".join([_PROXY_EVERYTHING, *_ad_host_patterns()])


def memory_dir() -> Path | None:
    """Return the in-memory directory Chromium works in; None when it is missing or too small to hold it."""
    directory = Path(BROWSER_SHARED_MEMORY_DIR)
    if not directory.is_dir():
        return None
    total_mb = shutil.disk_usage(directory).total // 1024**2
    if total_mb < BROWSER_SHARED_MEMORY_MIN_MB:
        log.warning(
            f"{LogTag.BROWSER} shared memory too small, Chromium works on disk and can freeze",
            total_mb=total_mb,
            needed_mb=BROWSER_SHARED_MEMORY_MIN_MB,
        )
        return None
    return directory


def chromium_argv(
    chromium: ChromiumBinary, profile_dir: str, user_agent: str | None, egress_proxy: str | None
) -> list[str]:
    """Build the full Chromium argv for one launch into its own fresh profile, through egress_proxy when set."""
    args = [chromium.path, "--remote-debugging-port=0", f"--user-data-dir={profile_dir}"]
    args.extend(
        a
        for a in CHROMIUM_DEFAULT_ARGS
        if not (chromium.fortress and a in FORTRESS_UNSUPPRESSED_DEFAULT_ARGS)
        and not (chromium.desktop and a in DESKTOP_UNSUPPRESSED_DEFAULT_ARGS)
    )
    args.extend(_HOST_EXTRA_ARGS)
    if memory_dir() is None:
        args.append(_SHARE_ON_DISK)
    # Bounds the JS heap only (DOM, images and raster live outside V8): a ceiling, not a saving.
    args.append(f"--js-flags=--max-old-space-size={_JS_HEAP_MB}")
    # The window is the viewport, so pages paint edge to edge instead of into 800x600.
    args.append(f"--window-size={BROWSER_VIEWPORT_WIDTH},{BROWSER_VIEWPORT_HEIGHT}")
    # How sharp a pushed picture can be; every page is held at 1 until a viewer asks (page_fit.py).
    if chromium.has_screens:
        args.append(screens_switch(DESKTOP_SCREEN if chromium.desktop else ""))
    else:
        args.append(f"--force-device-scale-factor={BROWSER_FIT_FIXED_SCALE:g}")
    if browser_host_settings.BROWSER_HOST_TEST_CA_FILE:
        # A test stack's fixture site: its chain carries this CA, whose key Chrome then accepts.
        args.append(
            f"--ignore-certificate-errors-spki-list={spki_pin(browser_host_settings.BROWSER_HOST_TEST_CA_FILE)}"
        )
    # No ad host resolves, so no page reaches one.
    refusals = ",".join(f"MAP {pattern} ~NOTFOUND" for pattern in _ad_host_patterns())
    args.append(f"--host-rules={refusals}")
    if user_agent is not None:
        args.append(f"--user-agent={user_agent}")
    if egress_proxy is not None:
        args.append(f"--proxy-server={egress_proxy}")
        args.append(f"--proxy-bypass-list={proxy_bypass_list()}")
        args.append(f"--force-webrtc-ip-handling-policy={_WEBRTC_PROXIED_ONLY}")
    if chromium.desktop:
        # Chromium reads the last of a repeated switch, so these replace the defaults above.
        features = ",".join((*CHROMIUM_DISABLED_FEATURES, *DESKTOP_DISABLED_FEATURES))
        languages = ",".join(browser_host_settings.FORTRESS_LANGUAGES)
        args.extend([*DESKTOP_ARGS, f"--disable-features={features}", f"--accept-lang={languages}"])
    elif not browser_host_settings.BROWSER_HOST_HEADED:
        # The shell build is headless by construction and only knows the bare flag.
        args.append("--headless" if chromium.shell else "--headless=new")
    if chromium.fortress:
        args.extend(_fortress_persona_argv())
    return args


def _fortress_persona_argv() -> list[str]:
    """Pin every Fortress surface, so all contexts of the one engine present one identity."""
    languages = ",".join(browser_host_settings.FORTRESS_LANGUAGES)
    return [
        *FORTRESS_PERSONA_ARGS,
        f"--uxr-timezone={browser_host_settings.FORTRESS_TIMEZONE}",
        f"--uxr-languages={languages}",
        f"--accept-lang={languages}",
    ]


def chromium_env(chromium: ChromiumBinary) -> dict[str, str]:
    """Return the engine's environment: the host's, minus the session bus and proxy URL, plus Fortress's license when set.

    Chromium dials that bus on its UI thread at startup, after publishing its
    DevTools port, so a bus that is slow to answer stalls the CDP handshake.
    A blank license would shadow ~/.tilion/license.jwt, so only a set one is passed.
    """
    dropped = {_SESSION_BUS_VARIABLE, _FORTRESS_LICENSE_VARIABLE, EGRESS_PROXY_VARIABLE}
    env = {name: value for name, value in os.environ.items() if name not in dropped}
    if browser_host_settings.TILION_LICENSE_KEY is not None:
        env[_FORTRESS_LICENSE_VARIABLE] = (
            browser_host_settings.TILION_LICENSE_KEY.get_secret_value()
        )
    if chromium.desktop:
        env.update(DESKTOP_ENV, TZ=browser_host_settings.FORTRESS_TIMEZONE)
    return env


def _devtools_file_reader(profile_dir: str) -> Callable[[], Awaitable[str | None]]:
    """Read Chromium's root websocket URL from the DevToolsActivePort file it writes once listening.

    The file holds the port and the browser endpoint's path; it is created before
    it is written, so a partial read means "not yet".
    """
    port_file = Path(profile_dir) / "DevToolsActivePort"

    async def read() -> str | None:
        lines = port_file.read_text().splitlines() if port_file.exists() else []
        if len(lines) < 2 or not lines[0].strip().isdigit():
            return None
        return f"ws://127.0.0.1:{lines[0].strip()}{lines[1].strip()}"

    return read


@dataclass(eq=False, slots=True)
class Engine:
    """A launched engine process and the root connection every session dials beside."""

    kind: BrowserEngine
    proc: asyncio.subprocess.Process
    root_mux: CdpMux
    root_ws_url: str
    profile_dir: str | None
    sampler: ProcessSampler | None
    # Engine-tree memory with no session open: what the per-session estimate subtracts.
    base_memory_mb: float
    #: Whether the engine is Fortress, which fingerprints itself.
    fortress: bool
    #: Whether its windows can move to a finer screen, and how tall they are.
    has_screens: bool
    window_height: int

    @classmethod
    async def launch(
        cls,
        kind: BrowserEngine,
        chromium: ChromiumBinary | None,
        user_agent: str | None,
        egress_proxy: str | None,
    ) -> Engine:
        """Start an engine and its root connection, reaching sites through egress_proxy when set.

        Nothing is left running when this raises.
        """
        profile_dir: str | None = None
        proc: asyncio.subprocess.Process | None = None
        try:
            if kind is BrowserEngine.OBSCURA:
                launched = await launch_obscura(egress_proxy=egress_proxy)
                proc, root_ws_url = launched.proc, launched.ws_url
            else:
                if chromium is None:
                    raise RuntimeError("chromium binary not resolved")
                profile_dir = tempfile.mkdtemp(prefix="gaia-browser-host-", dir=memory_dir())
                proc = await spawn_engine(
                    chromium_argv(chromium, profile_dir, user_agent, egress_proxy),
                    chromium_env(chromium),
                )
                root_ws_url = await until_published(proc, _devtools_file_reader(profile_dir))
            root_mux = CdpMux(root_ws_url)
            try:
                await root_mux.start()
            except TimeoutError as exc:
                raise EngineLaunchError(
                    f"engine published {root_ws_url} but did not finish the CDP handshake "
                    f"within {CDP_HANDSHAKE_TIMEOUT_SECONDS:.0f}s"
                ) from exc
            if kind is BrowserEngine.CHROMIUM:
                # Reports every page's crash on the root connection (page_recovery.py).
                await cdp_call(root_mux, "Target.setDiscoverTargets", {"discover": True})
        except BaseException:
            if proc is not None:
                await stop_process(proc)
            await _remove_profile(profile_dir)
            raise
        engine = cls(
            kind=kind,
            proc=proc,
            root_mux=root_mux,
            root_ws_url=root_ws_url,
            profile_dir=profile_dir,
            sampler=ProcessSampler.for_pid(proc.pid),
            base_memory_mb=0.0,
            fortress=chromium is not None and chromium.fortress,
            has_screens=chromium is not None and chromium.has_screens,
            window_height=chromium.window_height if chromium else BROWSER_VIEWPORT_HEIGHT,
        )
        engine.base_memory_mb = await engine.memory_mb() or 0.0
        return engine

    @property
    def alive(self) -> bool:
        """Whether the process runs and its root connection is open."""
        return self.proc.returncode is None and not self.root_mux.closed

    async def user_agent(self) -> str:
        """Return the User-Agent the engine announces."""
        return str((await cdp_call(self.root_mux, "Browser.getVersion"))["userAgent"])

    async def responsive(self, timeout: float) -> bool:
        """Whether the engine answers a round-trip on its root connection within timeout."""
        if not self.alive:
            return False
        try:
            await cdp_call(self.root_mux, "Target.getTargets", timeout=timeout)
        except Exception as exc:
            log.error(
                f"{LogTag.BROWSER} browser host CDP is unresponsive",
                error_type=type(exc).__name__,
            )
            return False
        return True

    async def memory_mb(self) -> float | None:
        """Memory of the engine's process tree, or None when it cannot be read."""
        return await asyncio.to_thread(process_tree_memory_mb, self.proc.pid)

    async def wait_failed(self) -> EngineExit:
        """Return once the engine has stopped serving, saying how."""
        watches = {
            asyncio.ensure_future(self.proc.wait()): EngineExit.PROCESS_EXITED,
            asyncio.ensure_future(self.root_mux.wait_closed()): EngineExit.CONNECTION_CLOSED,
            asyncio.ensure_future(self._stops_answering()): EngineExit.STOPPED_ANSWERING,
        }
        try:
            done, _ = await asyncio.wait(list(watches), return_when=asyncio.FIRST_COMPLETED)
        finally:
            for watch in watches:
                watch.cancel()
        return watches[next(iter(done))]

    async def _stops_answering(self) -> None:
        strikes = 0
        while strikes < _LIVENESS_STRIKES:
            await asyncio.sleep(_LIVENESS_PROBE_INTERVAL_SECONDS)
            answered = await self.responsive(BROWSER_HOST_LIVENESS_TIMEOUT_SECONDS)
            strikes = 0 if answered else strikes + 1

    async def shutdown(self, *, graceful: bool = True) -> None:
        """Stop the process tree, close the root connection, and delete its profile.

        Not graceful for a failed engine: a frozen process never acts on a polite request.
        """
        await stop_process(self.proc, graceful=graceful)
        await self.root_mux.close()
        await _remove_profile(self.profile_dir)


async def launch_engine(
    kind: BrowserEngine,
    chromium: ChromiumBinary | None,
    user_agent: str | None,
    egress_proxy: str | None,
) -> tuple[Engine, str | None]:
    """Launch an engine, returning it and the User-Agent every later Chromium launch must announce.

    Headless Chromium sends "HeadlessChrome/<v>" in every User-Agent, which sites
    read as a bot (DuckDuckGo answered with a CAPTCHA); the first launch learns
    the plain form and relaunches once with it, keeping the client-hint brands.
    Fortress's persona pins its own User-Agent, so it is launched as is.
    """
    engine = await Engine.launch(kind, chromium, user_agent, egress_proxy)
    if kind is BrowserEngine.OBSCURA or engine.fortress or user_agent is not None:
        return engine, user_agent
    announced = await engine.user_agent()
    if _HEADLESS_MARKER not in announced:
        return engine, announced
    plain = announced.replace(_HEADLESS_MARKER, "Chrome/")
    await engine.shutdown()
    return await Engine.launch(kind, chromium, plain, egress_proxy), plain


async def _remove_profile(profile_dir: str | None) -> None:
    """Delete a launch's Chromium profile; every launch makes a fresh one."""
    if profile_dir is None:
        return
    try:
        await asyncio.to_thread(shutil.rmtree, profile_dir)
    except OSError as exc:
        log.warning(f"{LogTag.BROWSER} browser profile not removed", error_type=type(exc).__name__)
