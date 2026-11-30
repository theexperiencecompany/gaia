"""The stages a connector is held to on one runner, each a real call through the production path.

A stage passes, fails with the observed reason, or is skipped with what it lacked; it never
passes on a guess. Calls with a real key go through run_with_credential exactly as the agent's
calls do.
"""

from dataclasses import dataclass
from enum import StrEnum
import time

from app.constants.connectors import LOGIN_CODE_PLACEHOLDER
from app.models.connector_auth import CliLoginAuth, CodeViaArgs, FieldInput, KeyCredential
from app.models.connector_models import (
    CliConnectorSpec,
    ConnectorSpec,
    IdentityExtractor,
    RestConnectorSpec,
    SdkConnectorSpec,
    SdkRuntime,
)
from app.services.connectors.binding import Binding
from app.services.connectors.cli_login import last_line, login_argv, plain_text, read_prompt
from app.services.connectors.connect import extract_identity
from app.services.connectors.runner import ConnectorRunner, LoginSession, RunnerNotReadyError
from app.services.connectors.service import CallFailure, build_run_request, run_with_credential

# Never a real key: the provider must refuse it, and GAIA must read the refusal as an auth failure.
BAD_KEY = "gaia_conformance_bad_key_0123456789abcdef"
_DETAIL_CHARS = 160
# A login gets this long to print its link, then must still be waiting for approval after the settle.
_LOGIN_PROBE_SECONDS = 90
_LOGIN_SETTLE_SECONDS = 8
_LOGIN_REACT_SECONDS = 20
# Never a code a provider issued: the CLI must refuse it.
_BOGUS_LOGIN_CODE = "GAIA-BOGUS-0000"


class Stage(StrEnum):
    SPEC = "spec valid"
    INSTALL = "install"
    LOGIN = "login link"
    BAD_KEY = "bad key refused"
    VERIFY = "verify"
    READ = "read"
    WRITE = "write+cleanup"


class Outcome(StrEnum):
    PASS = "pass"
    SKIP = "skip"
    FAIL = "fail"


@dataclass(frozen=True)
class StageResult:
    stage: Stage
    outcome: Outcome
    detail: str = ""


@dataclass(frozen=True)
class CallOutput:
    failure: CallFailure | None
    stdout: str
    stderr: str


@dataclass(frozen=True)
class Target:
    """Where one stage's calls go: a runner and the key it holds."""

    runner: ConnectorRunner
    credential: KeyCredential


def key_credential(spec: ConnectorSpec, key: str) -> KeyCredential:
    """Fill the spec's key fields from one env value: secret fields joined by ':', text fields their placeholder."""
    if spec.key is None:
        raise ValueError("this connector takes no key")
    secrets = [f for f in spec.key.fields if f.input is not FieldInput.TEXT]
    parts = key.split(":", len(secrets) - 1)
    if len(parts) != len(secrets):
        raise ValueError(f"the key needs {len(secrets)} parts joined by ':'")
    values = dict(zip((f.name for f in secrets), parts, strict=True))
    for text in (f for f in spec.key.fields if f.input is FieldInput.TEXT):
        values[text.name] = _example_value(text.placeholder) or key
    return KeyCredential(values=values)


def _example_value(placeholder: str | None) -> str | None:
    """A text field's placeholder as a value: drop a leading "e.g." the drafter often writes."""
    if not placeholder:
        return None
    return placeholder.removeprefix("e.g.").removeprefix("eg.").strip() or None


def _bad_key(spec: ConnectorSpec, key: str) -> str:
    """Repeat a never-issued key once per secret field, in key_credential's ':' form."""
    count = sum(1 for f in spec.key.fields if f.input is not FieldInput.TEXT) if spec.key else 1
    return ":".join([key] * count)


def _short(text: str) -> str:
    return " ".join(text.split())[-_DETAIL_CHARS:]


def _why(output: CallOutput) -> str:
    return f"{output.failure}: {_short(output.stderr or output.stdout)}"


async def call(spec: ConnectorSpec, argv: list[str], target: Target) -> CallOutput:
    """Run one call the way the agent's run would."""
    result = await run_with_credential(spec, argv, target.credential, runner=target.runner)
    return CallOutput(result.failure, result.stdout, result.stderr)


def _installed_check(spec: SdkConnectorSpec) -> list[str]:
    names = ", ".join(repr(p.name) for p in spec.install)
    if spec.sdk_runtime is SdkRuntime.NODE:
        return ["-e", f"for (const n of [{names}]) require.resolve(n); console.log('installed')"]
    # By distribution name: a package's import name often differs (google-genai is google.genai).
    return ["-c", f"import importlib.metadata as m; print([m.version(n) for n in ({names},)])"]


async def install_stage(spec: ConnectorSpec, runner: ConnectorRunner) -> StageResult:
    """Install the pinned packages and run something that needs them, with a key that works nowhere."""
    match spec:
        case RestConnectorSpec():
            return StageResult(Stage.INSTALL, Outcome.SKIP, "REST: nothing to install")
        case CliConnectorSpec():
            argv = spec.usage.help_args
        case SdkConnectorSpec():
            argv = _installed_check(spec)
    output = await call(spec, argv, Target(runner, key_credential(spec, _bad_key(spec, BAD_KEY))))
    if output.failure is not None:
        return StageResult(Stage.INSTALL, Outcome.FAIL, _why(output))
    return StageResult(Stage.INSTALL, Outcome.PASS, " ".join(output.stdout.split())[:60])


@dataclass
class _LoginProbe:
    """One CLI login run up to the human step: what it printed, and whether it still waits."""

    spec: CliConnectorSpec
    method: CliLoginAuth
    session: LoginSession
    transcript: str = ""
    then_args: list[str] | None = None

    async def read_for(self, seconds: float) -> str | None:
        """Read for seconds, starting then_args when the first run exits 0; why it stopped, or None."""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            chunk = await self.session.read(1.0)
            if chunk is None:
                if self.session.exit_code == 0 and self.then_args is not None:
                    await self.session.start(login_argv(self.spec, self.method, self.then_args))
                    self.then_args = None
                    continue
                return f"exited {self.session.exit_code}: {_short(self.transcript)}"
            self.transcript += plain_text(chunk)
        return None

    async def bogus_code_refused(self) -> str:
        """Hand the CLI a code no provider issued; it must refuse it, proving the code reaches it."""
        entry = self.method.code_from_browser
        if isinstance(entry, CodeViaArgs):
            args = [a.replace(LOGIN_CODE_PLACEHOLDER, _BOGUS_LOGIN_CODE) for a in entry.args]
            rc, output = await self.session.run_aside((self.spec.command, *args))
            return (
                f"bogus code refused (exit {rc}): {last_line(plain_text(output))}"
                if rc
                else ("FAIL: a bogus code was accepted")
            )
        before = len(self.transcript)
        await self.session.write(_BOGUS_LOGIN_CODE + ("\r" if self.method.tty else "\n"))
        stopped = await self.read_for(_LOGIN_REACT_SECONDS)
        reaction = _short(self.transcript[before:])
        return (
            f"bogus code answered: {stopped or reaction}"
            if (stopped or reaction)
            else ("FAIL: the CLI ignored the typed code")
        )


async def login_stage(spec: ConnectorSpec, runner: ConnectorRunner) -> StageResult:
    """Start the CLI's own login, read the link and code it prints, and stop at the human step."""
    if not isinstance(spec, CliConnectorSpec) or spec.cli_login is None:
        return StageResult(Stage.LOGIN, Outcome.SKIP, "no CLI login")
    method = spec.cli_login
    binding = Binding(env=dict(method.env), files=(), capture_paths=(), secrets=())
    argv = login_argv(spec, method, method.args)
    request = build_run_request(spec, argv, binding, _LOGIN_PROBE_SECONDS * 3)
    try:
        async with runner.login(request) as session:
            probe = _LoginProbe(spec, method, session, then_args=method.then_args)
            if method.start_input is not None:
                await session.write(method.start_input)
            prompt = None
            deadline = time.monotonic() + _LOGIN_PROBE_SECONDS
            while prompt is None and time.monotonic() < deadline:
                if stopped := await probe.read_for(1.0):
                    return StageResult(Stage.LOGIN, Outcome.FAIL, stopped)
                prompt = read_prompt(method, probe.transcript)
            if prompt is None:
                return StageResult(
                    Stage.LOGIN, Outcome.FAIL, f"no link: {_short(probe.transcript)}"
                )
            if stopped := await probe.read_for(_LOGIN_SETTLE_SECONDS):
                return StageResult(Stage.LOGIN, Outcome.FAIL, f"stopped waiting, {stopped}")
            detail = f"{prompt.verification_url} code {prompt.user_code}; waits for approval"
            if method.code_from_browser is not None:
                detail += f"; {await probe.bogus_code_refused()}"
    except RunnerNotReadyError as error:
        return StageResult(Stage.LOGIN, Outcome.FAIL, _short(error.result.stderr))
    outcome = Outcome.FAIL if "FAIL:" in detail else Outcome.PASS
    return StageResult(Stage.LOGIN, outcome, detail)


async def bad_key_stage(
    spec: ConnectorSpec, runner: ConnectorRunner, bad_key: str = BAD_KEY
) -> StageResult:
    """Run the verify call with a key the provider has never issued; it must read as an auth failure."""
    output = await call(
        spec, spec.verify.args, Target(runner, key_credential(spec, _bad_key(spec, bad_key)))
    )
    if output.failure is CallFailure.AUTH:
        return StageResult(Stage.BAD_KEY, Outcome.PASS, "refused as auth")
    return StageResult(Stage.BAD_KEY, Outcome.FAIL, _why(output))


async def verify_stage(spec: ConnectorSpec, target: Target) -> StageResult:
    """Run the verify call with the real key and require the account it names."""
    output = await call(spec, spec.verify.args, target)
    if output.failure is not None:
        return StageResult(Stage.VERIFY, Outcome.FAIL, _why(output))
    identity = extract_identity(spec.verify.identity, output.stdout)
    if not identity:
        # Connect accepts this too and shows "your account": the key is proven, the name is not.
        return StageResult(
            Stage.VERIFY, Outcome.PASS, f"key proven, names no account: {_short(output.stdout)}"
        )
    return StageResult(Stage.VERIFY, Outcome.PASS, f"as {identity}")


async def read_stage(
    spec: ConnectorSpec, target: Target, argv: list[str], expect: str
) -> StageResult:
    """Run one read journey and require the expected text in its output."""
    output = await call(spec, argv, target)
    if output.failure is not None:
        return StageResult(Stage.READ, Outcome.FAIL, _why(output))
    if expect not in output.stdout:
        return StageResult(Stage.READ, Outcome.FAIL, f"{expect!r} not in: {_short(output.stdout)}")
    return StageResult(Stage.READ, Outcome.PASS, " ".join(argv)[:60])


@dataclass(frozen=True)
class WriteJourney:
    """Create one throwaway thing, delete it, and check the provider no longer has it."""

    create: list[str]
    cleanup: list[str]
    gone: list[str]
    # Where create's JSON names the new thing; None means its id is the {name} the run chose.
    id_path: str | None = None


def _fill(argv: list[str], **values: str) -> list[str]:
    filled = []
    for arg in argv:
        for key, value in values.items():
            arg = arg.replace(f"{{{key}}}", value)
        filled.append(arg)
    return filled


async def write_stage(
    spec: ConnectorSpec, target: Target, journey: WriteJourney, name: str
) -> StageResult:
    """Create, clean up and confirm the deletion on the provider's side."""
    created = await call(spec, _fill(journey.create, name=name), target)
    if created.failure is not None:
        return StageResult(Stage.WRITE, Outcome.FAIL, f"create {_why(created)}")
    thing = (
        extract_identity(IdentityExtractor(json_path=journey.id_path), created.stdout)
        if journey.id_path
        else name
    )
    if not thing:
        return StageResult(Stage.WRITE, Outcome.FAIL, f"no id in: {_short(created.stdout)}")
    removed = await call(spec, _fill(journey.cleanup, id=thing, name=name), target)
    if removed.failure is not None:
        return StageResult(Stage.WRITE, Outcome.FAIL, f"cleanup of {thing} {_why(removed)}")
    after = await call(spec, _fill(journey.gone, id=thing, name=name), target)
    if after.failure is None and thing in after.stdout:
        return StageResult(Stage.WRITE, Outcome.FAIL, f"{thing} still listed after cleanup")
    return StageResult(Stage.WRITE, Outcome.PASS, f"{thing} created, deleted, gone")
