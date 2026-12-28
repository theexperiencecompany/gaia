"""The file-walking hygiene gates (scripts/ci/checks.mjs).

These gates decide what gets scanned, and getting that wrong is invisible: a
scan over zero files prints "✓ All files within size limits" and exits 0, which
reads exactly like a clean repo. That is the failure this file exists to catch —
the lane cannot tell you it checked nothing, so a test has to.

Driven as the real script against throwaway git repos: `checks.mjs` resolves its
file list with `git ls-files` relative to the working directory, so pointing it
at a sandbox repo scopes the whole gate without stubbing anything.
"""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import textwrap

import pytest

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node is not on PATH")

REPO_ROOT = Path(__file__).resolve().parents[3]
CHECKS = REPO_ROOT / "scripts" / "ci" / "checks.mjs"

# checks.mjs's own hard cap; a file past it must fail the gate outright.
HARD_LIMIT = 1200


def _repo(tmp_path: Path) -> Path:
    """Return a throwaway git repo — `git ls-files` is the gate's full-scan source."""
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    return tmp_path


def _add(repo: Path, rel: str, lines: int) -> None:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(f"export const v{i} = {i};" for i in range(lines)))
    subprocess.run(["git", "add", rel], cwd=repo, check=True)


NODE = shutil.which("node")


def _run(
    repo: Path, *args: str, changed_files: str | None = None
) -> subprocess.CompletedProcess[str]:
    # PATH inherited: node and git come from the mise-managed toolchain, not a
    # fixed system path. CHANGED_FILES is set explicitly per case so a value
    # leaking in from the surrounding lane cannot silently rescope the gate.
    env = {"PATH": os.environ["PATH"], "CHANGED_FILES": changed_files or ""}
    assert NODE is not None
    return subprocess.run(
        [NODE, str(CHECKS), *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )


def test_the_full_scan_actually_scans(tmp_path: Path) -> None:
    """A full scan must look at the repo, not at an empty list.

    The regression: `explicitFileList()` read `process.argv` itself, so once the
    gates became subcommands of checks.mjs it picked up the subcommand NAME
    ("file-sizes") as an explicitly-scoped file. That list filtered to zero real
    paths, so every full scan took the explicit path over nothing and reported
    success — a green gate that had checked no files at all.
    """
    repo = _repo(tmp_path)
    _add(repo, "src/huge.ts", HARD_LIMIT + 50)

    process = _run(repo, "file-sizes")

    assert process.returncode == 1, f"gate passed over an oversized file\n{process.stdout}"
    assert "src/huge.ts" in process.stdout + process.stderr


def test_a_flag_does_not_switch_the_gate_to_explicit_mode(tmp_path: Path) -> None:
    # Same trap one step along: a bare `--quiet` must stay a flag. Counted as a
    # file it would filter to nothing and hand back the same vacuous green.
    repo = _repo(tmp_path)
    _add(repo, "src/huge.ts", HARD_LIMIT + 50)

    process = _run(repo, "file-sizes", "--quiet")

    assert process.returncode == 1, f"gate passed over an oversized file\n{process.stdout}"


def test_changed_files_still_scopes_the_scan(tmp_path: Path) -> None:
    # The other half of the contract: when a lane DOES name its files, the gate
    # must honour that and ignore everything else in the repo.
    repo = _repo(tmp_path)
    _add(repo, "src/huge.ts", HARD_LIMIT + 50)
    _add(repo, "src/small.ts", 10)

    process = _run(repo, "file-sizes", changed_files="src/small.ts")

    assert process.returncode == 0, process.stdout + process.stderr
    assert "src/huge.ts" not in process.stdout


def test_components_per_file_full_scan_reaches_the_repo(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    components = "\n".join(f"export function Widget{i}() {{ return null; }}" for i in range(4))
    # One directory below the scanned root: the gate's full-scan pathspec is
    # `apps/web/src/**/*.tsx`, whose literal `/` after `**` needs a nested path.
    (repo / "apps/web/src/features").mkdir(parents=True)
    (repo / "apps/web/src/features/many.tsx").write_text(components)
    subprocess.run(["git", "add", "apps/web/src/features/many.tsx"], cwd=repo, check=True)

    process = _run(repo, "components-per-file")

    assert process.returncode == 1, f"gate passed over a 4-component file\n{process.stdout}"
    assert "apps/web/src/features/many.tsx" in process.stderr


@pytest.mark.parametrize(
    ("sub", "rel"),
    [
        ("file-sizes", "src/gone.ts"),
        ("components-per-file", "apps/web/src/features/gone.tsx"),
        ("types-location", "apps/web/src/gone.ts"),
    ],
)
def test_a_full_scan_skips_a_file_deleted_but_not_staged(
    tmp_path: Path, sub: str, rel: str
) -> None:
    # A plain `rm` leaves the path in the index, so `git ls-files` still lists it.
    repo = _repo(tmp_path)
    _add(repo, rel, 10)
    (repo / rel).unlink()

    process = _run(repo, sub)

    assert process.returncode == 0, process.stdout + process.stderr
    assert "ENOENT" not in process.stderr


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a mode-000 directory")
def test_a_full_scan_fails_on_a_file_it_cannot_read(tmp_path: Path) -> None:
    # git reports a file under an unreadable directory as deleted; the gate must not skip it.
    repo = _repo(tmp_path)
    rel = "apps/web/src/features/locked/card.tsx"
    _add(repo, rel, 10)
    locked = (repo / rel).parent
    locked.chmod(0)
    try:
        process = _run(repo, "components-per-file")
    finally:
        locked.chmod(0o755)

    assert process.returncode != 0, process.stdout + process.stderr
    assert "EACCES" in process.stderr


def test_types_location_full_scan_reaches_the_repo(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    types = "\n".join(f"export type T{i} = {{ a: number }};" for i in range(4))
    (repo / "apps/web/src").mkdir(parents=True)
    (repo / "apps/web/src/many.ts").write_text(types)
    subprocess.run(["git", "add", "apps/web/src/many.ts"], cwd=repo, check=True)

    process = _run(repo, "types-location", "--enforce")

    assert process.returncode == 1, f"gate passed over a 4-type file\n{process.stdout}"
    assert "apps/web/src/many.ts" in process.stdout


def _add_source(repo: Path, rel: str, src: str) -> None:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(src)
    subprocess.run(["git", "add", rel], cwd=repo, check=True)


def test_doc_comments_flags_a_narrating_jsdoc_and_an_in_function_banner(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    narration = "\n".join(f" * line {i}" for i in range(7))
    _add_source(
        repo,
        "src/a.ts",
        f"/**\n{narration}\n */\nexport function f() {{\n  // ---- Step 1 ----\n  return 1;\n}}\n",
    )

    process = _run(repo, "doc-comments")

    assert process.returncode == 1, process.stdout + process.stderr
    assert "src/a.ts:1  DS1" in process.stderr
    assert "src/a.ts:11  CM2" in process.stderr


def test_doc_comments_allows_file_headers_and_module_level_banners(tmp_path: Path) -> None:
    # The header block scripts/ci/CLAUDE.md requires, and the section banners
    # a registry file is made of, are the shape — not the slop.
    repo = _repo(tmp_path)
    header = "\n".join(f"// header line {i}" for i in range(10))
    _add_source(
        repo,
        "src/registry.ts",
        f"{header}\nexport const A = 1;\n// ---- Section two ----\nexport const B = 2;\n",
    )

    process = _run(repo, "doc-comments")

    assert process.returncode == 0, process.stdout + process.stderr


def test_doc_comments_flags_a_jsdoc_that_restates_its_declaration(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _add_source(repo, "src/b.ts", "/** The user id. */\nexport const userId = 1;\n")

    process = _run(repo, "doc-comments")

    assert process.returncode == 1
    assert "src/b.ts:1  DS5" in process.stderr


def test_doc_comments_reads_comments_not_strings_and_honours_a_shebang_header(
    tmp_path: Path,
) -> None:
    # A glob in a string ("src/**/*.tsx") once parsed as a 100-line JSDoc, and
    # a shebang line hid the header block the CI scripts are required to carry.
    repo = _repo(tmp_path)
    header = "\n".join(f" * header line {i}" for i in range(10))
    _add_source(
        repo,
        "scripts/tool.mjs",
        f'#!/usr/bin/env node\n/**\n{header}\n */\nimport {{ x }} from "./x.mjs";\n'
        'const globs = ["apps/web/src/**/*.tsx", "libs/**/*.ts"];\n'
        "const later = 1; // and a trailing comment */\n",
    )

    process = _run(repo, "doc-comments")

    assert process.returncode == 0, process.stdout + process.stderr


@pytest.mark.parametrize("sub", ["file-sizes"])
def test_an_unknown_subcommand_exits_two(tmp_path: Path, sub: str) -> None:
    # Guards the dispatch itself: a typo'd subcommand must be a hard error, not
    # a silent no-op that the lane would read as a pass.
    process = _run(_repo(tmp_path), f"{sub}-typo")

    assert process.returncode == 2
    assert "unknown subcommand" in process.stderr


# ---------------------------------------------------------------------------
# api-schema / api-schema-types
# ---------------------------------------------------------------------------

OPENAPI_JSON = "apps/api/openapi.json"
GENERATED_TYPES = "libs/shared/ts/src/api/generated/schema.d.ts"

# The two generators, faked: each writes what the test hands it through the
# environment, so a case decides whether regeneration reproduces the commit.
UV_STUB = """\
#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$REC/uv.log"
mkdir -p apps/api && printf '%s' "$FAKE_OPENAPI" > apps/api/openapi.json
"""
# The codegen toolchain's install, faked: it puts the codegen stub where pnpm would.
PNPM_STUB = """\
#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$REC/pnpm.log"
mkdir -p tools/api-codegen/node_modules/.bin
cp "$CODEGEN_STUB" tools/api-codegen/node_modules/.bin/openapi-typescript
"""


def _repo_beside_stubs(tmp_path: Path) -> Path:
    """Return the sandbox repo, apart from the stub bin dir the same tmp_path holds."""
    path = tmp_path / "repo"
    path.mkdir()
    return _repo(path)


def _commit(repo: Path, rel: str, content: str) -> None:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    subprocess.run(["git", "add", rel], cwd=repo, check=True)
    subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", rel],
        cwd=repo,
        check=True,
    )


def _stub_generators(tmp_path: Path, openapi: str, types: str) -> dict[str, str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in (("uv", UV_STUB), ("pnpm", PNPM_STUB)):
        stub = bin_dir / name
        stub.write_text(body)
        stub.chmod(0o755)
    # The api-schema check runs the codegen binary directly (it lives outside the
    # workspace); GAIA_OPENAPI_TS points it at this stub, which writes FAKE_TYPES
    # to whatever --output names.
    codegen = bin_dir / "openapi-typescript"
    codegen.write_text(
        textwrap.dedent(
            """\
            #!/usr/bin/env bash
            set -euo pipefail
            echo "$*" >> "$REC/codegen.log"
            out=""
            while [[ $# -gt 0 ]]; do
              case "$1" in
                --output) out="$2"; shift ;;
              esac
              shift
            done
            mkdir -p "$(dirname "$out")"
            printf '%s' "$FAKE_TYPES" > "$out"
            """
        )
    )
    codegen.chmod(0o755)
    rec = tmp_path / "rec"
    rec.mkdir()
    return {
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "REC": str(rec),
        "FAKE_OPENAPI": openapi,
        "FAKE_TYPES": types,
        "CHANGED_FILES": "",
        "GAIA_OPENAPI_TS": str(codegen),
        "CODEGEN_STUB": str(codegen),
    }


def _run_env(repo: Path, env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    assert NODE is not None
    return subprocess.run(
        [NODE, str(CHECKS), *args], cwd=repo, capture_output=True, text=True, check=False, env=env
    )


def test_api_schema_passes_when_regeneration_reproduces_the_commit(tmp_path: Path) -> None:
    repo = _repo_beside_stubs(tmp_path)
    _commit(repo, OPENAPI_JSON, '{"paths": {}}')
    _commit(repo, GENERATED_TYPES, "export interface paths {}\n")
    env = _stub_generators(tmp_path, '{"paths": {}}', "export interface paths {}\n")

    process = _run_env(repo, env, "api-schema")

    assert process.returncode == 0, process.stdout + process.stderr
    # Both generators ran — a check that diffed without regenerating passes vacuously.
    assert (tmp_path / "rec" / "uv.log").exists()
    assert (tmp_path / "rec" / "codegen.log").exists()


def test_api_schema_fails_on_drift_with_the_one_line_fix(tmp_path: Path) -> None:
    repo = _repo_beside_stubs(tmp_path)
    _commit(repo, OPENAPI_JSON, '{"paths": {}}')
    _commit(repo, GENERATED_TYPES, "export interface paths {}\n")
    env = _stub_generators(
        tmp_path, '{"paths": {"/api/v1/new": {}}}', "export interface paths {}\n"
    )

    process = _run_env(repo, env, "api-schema")

    assert process.returncode == 1, "a stale openapi.json passed the drift gate"
    assert "API schema drifted — run `mise api:types` and commit" in process.stderr
    assert OPENAPI_JSON in process.stdout


def test_api_schema_passes_a_regeneration_staged_for_the_commit(tmp_path: Path) -> None:
    """Regression: the pre-commit hook read a staged regeneration as drift, so no commit could carry one."""
    repo = _repo_beside_stubs(tmp_path)
    _commit(repo, OPENAPI_JSON, '{"paths": {}}')
    _commit(repo, GENERATED_TYPES, "export interface paths {}\n")
    regenerated = '{"paths": {"/api/v1/new": {}}}'
    (repo / OPENAPI_JSON).write_text(regenerated)
    subprocess.run(["git", "add", OPENAPI_JSON], cwd=repo, check=True)
    env = _stub_generators(tmp_path, regenerated, "export interface paths {}\n")

    process = _run_env(repo, env, "api-schema")

    assert process.returncode == 0, process.stdout + process.stderr


def test_api_schema_fails_when_the_staged_file_is_not_what_regeneration_writes(
    tmp_path: Path,
) -> None:
    repo = _repo_beside_stubs(tmp_path)
    _commit(repo, OPENAPI_JSON, '{"paths": {}}')
    _commit(repo, GENERATED_TYPES, "export interface paths {}\n")
    (repo / OPENAPI_JSON).write_text('{"paths": {"/hand-edited": {}}}')
    subprocess.run(["git", "add", OPENAPI_JSON], cwd=repo, check=True)
    env = _stub_generators(
        tmp_path, '{"paths": {"/api/v1/new": {}}}', "export interface paths {}\n"
    )

    process = _run_env(repo, env, "api-schema")

    assert process.returncode == 1, "a hand-edited staged openapi.json passed the drift gate"
    assert OPENAPI_JSON in process.stdout


ANALYTICS_CATALOG = "libs/shared/ts/src/analytics/generated/analytics-catalog.json"


def test_analytics_catalog_needs_no_node_modules(tmp_path: Path) -> None:
    """Regression: without node_modules the hook died on `pnpm exec biome` and left the JSON rewritten."""
    repo = _repo_beside_stubs(tmp_path)
    catalog = '{\n  "events": [\n    "chat:message_submitted"\n  ]\n}\n'
    _commit(repo, ANALYTICS_CATALOG, catalog)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stubs = {
        "uv": f"#!/usr/bin/env bash\nprintf '%s' '{catalog}' > {ANALYTICS_CATALOG}\n",
        "pnpm": "#!/usr/bin/env bash\necho 'Command \"biome\" not found' >&2\nexit 254\n",
    }
    for name, body in stubs.items():
        (bin_dir / name).write_text(body)
        (bin_dir / name).chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "CHANGED_FILES": ""}

    process = _run_env(repo, env, "analytics-catalog")

    assert process.returncode == 0, process.stdout + process.stderr
    assert (repo / ANALYTICS_CATALOG).read_text() == catalog


def _schema_repo(tmp_path: Path) -> Path:
    repo = _repo(tmp_path)
    _commit(repo, OPENAPI_JSON, '{"components": {"schemas": {"TodoResponse": {}, "Todo": {}}}}')
    return repo


def test_a_hand_written_twin_of_a_schema_type_fails(tmp_path: Path) -> None:
    repo = _schema_repo(tmp_path)
    _add_text(
        repo,
        "apps/web/src/features/todo/types.ts",
        "export interface TodoResponse { id: string }\n",
    )

    process = _run(repo, "api-schema-types")

    assert process.returncode == 1, f"a hand-written TodoResponse passed\n{process.stdout}"
    assert "apps/web/src/features/todo/types.ts: TodoResponse" in process.stdout
    assert 'import type { TodoResponse } from "@gaia/shared/api/generated"' in process.stdout


def test_an_alias_onto_the_generated_type_is_not_a_twin(tmp_path: Path) -> None:
    # `type Todo = TodoResponse` names the generated type for a feature's
    # consumers; it has no fields of its own, so it cannot drift.
    repo = _schema_repo(tmp_path)
    _add_text(
        repo,
        "apps/web/src/features/todo/types.ts",
        'import type { TodoResponse } from "@shared/api/generated";\n'
        "export type TodoResponse = TodoResponse;\n",
    )

    process = _run(repo, "api-schema-types")

    assert process.returncode == 0, process.stdout


def test_an_alias_of_an_imported_generated_binding_is_not_a_twin(tmp_path: Path) -> None:
    # A type-plus-const pair needs a local alias of a renamed import.
    repo = _schema_repo(tmp_path)
    _add_text(
        repo,
        "apps/web/src/features/todo/types.ts",
        'import type { TodoResponse as TodoRow } from "@shared/api/generated";\n'
        "export type TodoResponse = TodoRow;\n"
        'export const TodoResponse = { id: "" } as const satisfies TodoRow;\n',
    )

    process = _run(repo, "api-schema-types")

    assert process.returncode == 0, process.stdout


def test_an_alias_of_a_generated_types_field_is_not_a_twin(tmp_path: Path) -> None:
    repo = _schema_repo(tmp_path)
    _add_text(
        repo,
        "libs/shared/ts/src/types/todo.ts",
        'import type { TodoResponse } from "../api/generated";\n'
        'export type TodoStatus = TodoResponse["status"];\n',
    )

    process = _run(repo, "api-schema-types")

    assert process.returncode == 0, process.stdout


def test_an_alias_of_a_hand_written_type_is_a_twin(tmp_path: Path) -> None:
    repo = _schema_repo(tmp_path)
    _add_text(
        repo,
        "apps/web/src/features/todo/types.ts",
        "interface TodoRow { id: string }\nexport type TodoResponse = TodoRow;\n",
    )

    process = _run(repo, "api-schema-types")

    assert process.returncode == 1, process.stdout


def test_an_untyped_api_service_call_in_web_feature_code_fails(tmp_path: Path) -> None:
    repo = _schema_repo(tmp_path)
    _add_text(
        repo,
        "apps/web/src/features/todo/api/todoApi.ts",
        'import { apiService } from "@/lib/api/service";\n'
        'export const list = () => apiService.get<{ id: string }[]>("/todos");\n',
    )

    process = _run(repo, "api-schema-types")

    assert process.returncode == 1, f"an untyped apiService call passed\n{process.stdout}"
    assert "apps/web/src/features/todo/api/todoApi.ts:1,2" in process.stdout
    assert '"@/lib/api/typed"' in process.stdout


def test_an_import_list_entry_is_not_a_declaration(tmp_path: Path) -> None:
    # `  type TodoResponse,` inside a multi-line `import type {...}` is a use,
    # not a declaration — the first version of the regex flagged it.
    repo = _schema_repo(tmp_path)
    _add_text(
        repo,
        "apps/web/src/features/todo/Row.tsx",
        'import {\n  type TodoResponse,\n  todoApi,\n} from "./api";\n\nexport const x = todoApi;\n',
    )

    process = _run(repo, "api-schema-types")

    assert process.returncode == 0, process.stdout


def _add_text(repo: Path, rel: str, content: str) -> None:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    subprocess.run(["git", "add", rel], cwd=repo, check=True)


# ---------------------------------------------------------------------------
# api-schema-types: the API-type directories, the shape twins, the baselines
# ---------------------------------------------------------------------------

# Properties, not just names: the shape rule compares field SETS, so a schema
# with no `properties` cannot be twinned by anything.
SHAPE_OPENAPI = (
    '{"components": {"schemas": {"TodoResponse": {"properties": '
    '{"id": {}, "title": {}, "created_at": {}, "is_done": {}}}, '
    '"TodoSummary": {"properties": {"id": {}, "title": {}, "description": {}}}}}}'
)


def _shape_repo(tmp_path: Path) -> Path:
    repo = _repo(tmp_path)
    _commit(repo, OPENAPI_JSON, SHAPE_OPENAPI)
    return repo


def _baseline(repo: Path, name: str, lines: str) -> None:
    _add_text(repo, f"scripts/ci/baselines/{name}", lines)


def test_a_declaration_in_an_api_type_directory_is_banned_whatever_it_is_called(
    tmp_path: Path,
) -> None:
    # The name gate misses it (TodoRow is no schema's name) and so does the
    # shape gate (one field). The directory is what makes it a twin.
    repo = _shape_repo(tmp_path)
    _add_text(
        repo,
        "apps/web/src/features/todo/api/todoApi.ts",
        "export interface TodoRow { id: string }\n",
    )

    process = _run(repo, "api-schema-types")

    assert process.returncode == 1, f"a hand-declared type in an api/ dir passed\n{process.stdout}"
    assert "apps/web/src/features/todo/api/todoApi.ts:TodoRow" in process.stdout


def test_a_re_export_in_an_api_type_directory_is_allowed(tmp_path: Path) -> None:
    repo = _shape_repo(tmp_path)
    _add_text(
        repo,
        "apps/mobile/src/features/todo/api/todo-api.ts",
        'export type { TodoResponse } from "@gaia/shared/api/generated";\n',
    )

    process = _run(repo, "api-schema-types")

    assert process.returncode == 0, process.stdout


def test_a_baselined_declaration_does_not_fail_and_a_stale_line_does_not_either(
    tmp_path: Path,
) -> None:
    # The ratchet: a known violation passes, and emptying the baseline must not
    # red the PR that empties it — the stale line is reported, not failed.
    repo = _shape_repo(tmp_path)
    _add_text(
        repo,
        "apps/web/src/features/todo/api/todoApi.ts",
        "export interface TodoRow { id: string }\n",
    )
    _baseline(
        repo,
        "api-declared-types.txt",
        "# known\napps/web/src/features/todo/api/todoApi.ts:TodoRow\n"
        "apps/web/src/features/todo/api/todoApi.ts:AlreadyFixed\n",
    )

    process = _run(repo, "api-schema-types")

    assert process.returncode == 0, process.stdout
    assert "AlreadyFixed" in process.stdout, "a stale baseline line was not reported"


def test_a_type_with_a_schemas_fields_under_another_name_is_a_twin(
    tmp_path: Path,
) -> None:
    # Renamed AND re-cased: `created_at` and `createdAt` are one field.
    repo = _shape_repo(tmp_path)
    _add_text(
        repo,
        "apps/web/src/components/TodoCard.tsx",
        "export interface TodoCardModel {\n"
        "  id: string;\n"
        "  createdAt: string;\n"
        "  isDone: boolean;\n"
        "}\n",
    )

    process = _run(repo, "api-schema-types")

    assert process.returncode == 1, f"a renamed twin passed\n{process.stdout}"
    assert "apps/web/src/components/TodoCard.tsx:TodoCardModel=TodoResponse" in process.stdout


def test_a_type_that_shares_too_few_fields_is_not_a_twin(tmp_path: Path) -> None:
    repo = _shape_repo(tmp_path)
    _add_text(
        repo,
        "apps/web/src/components/TodoCard.tsx",
        "export interface TodoCardProps {\n"
        "  id: string;\n"
        "  onToggle: () => void;\n"
        "  className: string;\n"
        "}\n",
    )

    process = _run(repo, "api-schema-types")

    assert process.returncode == 0, process.stdout


def test_a_baselined_twin_stays_baselined_when_it_matches_another_model_first(
    tmp_path: Path,
) -> None:
    # The model in a line is a label: models change, and the first one matched moves with them.
    repo = _shape_repo(tmp_path)
    _add_text(
        repo,
        "apps/web/src/components/TodoCard.tsx",
        "export interface TodoCardModel {\n  id: string;\n  createdAt: string;\n  isDone: boolean;\n}\n",
    )
    _baseline(
        repo,
        "api-shape-twins.txt",
        "# known\napps/web/src/components/TodoCard.tsx:TodoCardModel=OldName\n",
    )

    process = _run(repo, "api-schema-types")

    assert process.returncode == 0, process.stdout
    assert "no longer match" not in process.stdout


def test_a_model_of_three_fields_is_too_generic_to_twin(tmp_path: Path) -> None:
    repo = _shape_repo(tmp_path)
    _add_text(
        repo,
        "apps/web/src/components/ReminderCard.tsx",
        "export interface Reminder {\n"
        "  id: string;\n"
        "  title: string;\n"
        "  description: string;\n"
        "  dueAt: string;\n"
        "}\n",
    )

    process = _run(repo, "api-schema-types")

    assert process.returncode == 0, process.stdout


def test_fields_after_a_callback_member_are_still_compared(tmp_path: Path) -> None:
    # The `>` of `=>` once closed the declaration, so every field after a callback went unread.
    repo = _shape_repo(tmp_path)
    _add_text(
        repo,
        "apps/web/src/components/TodoCard.tsx",
        "export interface TodoCardProps {\n"
        "  onToggle: () => void;\n"
        "  id: string;\n"
        "  title: string;\n"
        "  createdAt: string;\n"
        "  isDone: boolean;\n"
        "}\n",
    )

    process = _run(repo, "api-schema-types")

    assert process.returncode == 1, f"a twin hidden behind a callback passed\n{process.stdout}"
    assert "apps/web/src/components/TodoCard.tsx:TodoCardProps=TodoResponse" in process.stdout


def test_a_hand_written_d_ts_is_scanned(tmp_path: Path) -> None:
    # `.d.ts` is in the size gates' global ignore list. This gate must not
    # inherit it: the generated file is exempt by path, so every other `.d.ts`
    # is hand-written and drifts exactly like a `.ts`.
    repo = _shape_repo(tmp_path)
    _add_text(
        repo,
        "apps/web/src/types/legacy.d.ts",
        "export interface TodoResponse { id: string }\n",
    )

    process = _run(repo, "api-schema-types")

    assert process.returncode == 1, f"a twin in a .d.ts passed\n{process.stdout}"
    assert "apps/web/src/types/legacy.d.ts: TodoResponse" in process.stdout


# ---------------------------------------------------------------------------
# api-client-imports
# ---------------------------------------------------------------------------


def test_a_raw_mobile_api_client_import_fails(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _add_text(
        repo,
        "apps/mobile/src/features/todo/api/todo-api.ts",
        'import { apiService } from "@/lib/api";\n'
        'export const list = () => apiService.get("/todos");\n',
    )

    process = _run(repo, "api-client-imports")

    assert process.returncode == 1, f"a raw client import passed\n{process.stdout}"
    assert "apps/mobile/src/features/todo/api/todo-api.ts:1" in process.stdout


def test_a_relative_import_of_the_raw_mobile_client_fails_too(tmp_path: Path) -> None:
    # Import STATEMENTS, not an identifier grep: the relative spelling reaches
    # the same module and must be caught the same way.
    repo = _repo(tmp_path)
    _add_text(
        repo,
        "apps/mobile/src/features/todo/api/todo-api.ts",
        'import { apiService } from "../../../lib/api";\nexport const x = apiService;\n',
    )

    process = _run(repo, "api-client-imports")

    assert process.returncode == 1, process.stdout


def test_a_mention_of_api_service_that_is_not_an_import_is_not_a_violation(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path)
    _add_text(
        repo,
        "apps/mobile/src/features/todo/api/todo-api.ts",
        "// apiService is the raw client; this module must not reach it.\n"
        "const apiService = null;\nexport const x = apiService;\n",
    )

    process = _run(repo, "api-client-imports")

    assert process.returncode == 0, process.stdout


def test_the_mobile_api_lib_may_import_itself(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _add_text(
        repo,
        "apps/mobile/src/lib/query-provider.ts",
        'import { apiService } from "./api";\nexport const x = apiService;\n',
    )

    process = _run(repo, "api-client-imports")

    assert process.returncode == 0, process.stdout


def test_a_baselined_raw_client_import_does_not_fail(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _add_text(
        repo,
        "apps/mobile/src/features/todo/api/todo-api.ts",
        'import { apiService } from "@/lib/api";\nexport const x = apiService;\n',
    )
    _baseline(
        repo,
        "mobile-api-client-imports.txt",
        "apps/mobile/src/features/todo/api/todo-api.ts\n",
    )

    process = _run(repo, "api-client-imports")

    assert process.returncode == 0, process.stdout


# ---------------------------------------------------------------------------
# bot-handles: one canonical handle per platform, every spoken-of link agrees
# ---------------------------------------------------------------------------

BOT_HANDLES_SOURCE = "libs/shared/bot-identity.json"
WHATSAPP = "12038429512"
TELEGRAM = "heygaia_bot"
DISCORD = "puRWnQ7hV5"


def _handles_repo(
    tmp_path: Path,
    whatsapp: str = WHATSAPP,
    telegram: str = TELEGRAM,
    discord: str = DISCORD,
) -> Path:
    repo = _repo(tmp_path)
    _add_text(
        repo,
        BOT_HANDLES_SOURCE,
        json.dumps(
            {
                "whatsappNumber": whatsapp,
                "telegramUsername": telegram,
                "discordInviteCode": discord,
                "discordCommunityUrl": "https://discord.heygaia.io",
            }
        ),
    )
    return repo


def test_a_stale_whatsapp_link_fails_and_names_the_file(tmp_path: Path) -> None:
    repo = _handles_repo(tmp_path)
    _add_text(repo, "docs/quick-start.mdx", "[WhatsApp](https://wa.me/12762088737)\n")

    process = _run(repo, "bot-handles")

    assert process.returncode == 1
    assert "docs/quick-start.mdx" in process.stderr
    assert "12762088737" in process.stderr


def test_a_stale_telegram_username_fails(tmp_path: Path) -> None:
    repo = _handles_repo(tmp_path)
    _add_text(repo, "README.md", "[Telegram](https://t.me/some_other_bot)\n")

    process = _run(repo, "bot-handles")

    assert process.returncode == 1
    assert "some_other_bot" in process.stderr


def test_a_stale_discord_invite_fails(tmp_path: Path) -> None:
    repo = _handles_repo(tmp_path)
    _add_text(repo, "libs/help.ts", 'url: "https://discord.gg/gaia"\n')

    process = _run(repo, "bot-handles")

    assert process.returncode == 1
    assert "gaia" in process.stderr


def test_a_domain_that_only_ends_like_a_chat_link_is_not_one(tmp_path: Path) -> None:
    repo = _handles_repo(tmp_path)
    _add_text(repo, "servers.jsonl", '"https://api.diffit.me/mcp" "https://aqwa.me/123"\n')

    process = _run(repo, "bot-handles")

    assert process.returncode == 0, process.stderr


def test_telegram_usernames_compare_case_insensitively(tmp_path: Path) -> None:
    repo = _handles_repo(tmp_path)
    _add_text(repo, "README.md", "[Telegram](https://t.me/HeyGaia_Bot)\n")

    process = _run(repo, "bot-handles")

    assert process.returncode == 0, process.stderr


def test_a_missing_canonical_handle_fails_loudly(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _add_text(repo, "README.md", "[Telegram](https://t.me/heygaia_bot)\n")

    process = _run(repo, "bot-handles")

    assert process.returncode == 1
    assert BOT_HANDLES_SOURCE in process.stderr


# ---------------------------------------------------------------------------
# heroui-style-overrides: the design system owns a HeroUI component's look
# ---------------------------------------------------------------------------

HERO_FILE = "apps/web/src/features/demo/Card.tsx"


def _hero_component(jsx: str, imports: str = "Button, Chip, Modal") -> str:
    return f'import {{ {imports} }} from "@heroui/react";\n\nexport function Demo() {{\n  return {jsx};\n}}\n'


@pytest.mark.parametrize(
    ("jsx", "entry"),
    [
        ('<Button className="bg-zinc-800">x</Button>', "Button:bg-zinc-800"),
        ('<Button className="hover:text-zinc-400">x</Button>', "Button:hover:text-zinc-400"),
        ('<Chip className="border-zinc-700">x</Chip>', "Chip:border-zinc-700"),
        ('<Chip className="border-t-red-500">x</Chip>', "Chip:border-t-red-500"),
        ('<Chip className="rounded-full">x</Chip>', "Chip:rounded-full"),
        ('<Chip className="!px-2">x</Chip>', "Chip:!px-2"),
        ('<Modal.Body className="p-0">x</Modal.Body>', "Modal.Body:p-0"),
        (
            '<Button className={cn("w-full", open && "bg-[#00bbff]")}>x</Button>',
            "Button:bg-[#00bbff]",
        ),
        ('<Button className={`w-full ${a ? "rounded-xl" : ""}`}>x</Button>', "Button:rounded-xl"),
        ("<Button style={{ borderRadius: 8 }}>x</Button>", "Button:style.borderRadius"),
        ("<Button style={{ color: 'red' }}>x</Button>", "Button:style.color"),
        (
            '<Chip className={toneVariants({ tone: "muted", className: "bg-zinc-800" })}>x</Chip>',
            "Chip:bg-zinc-800",
        ),
    ],
)
def test_a_heroui_style_override_fails(tmp_path: Path, jsx: str, entry: str) -> None:
    repo = _repo(tmp_path)
    _add_text(repo, HERO_FILE, _hero_component(jsx))

    process = _run(repo, "heroui-style-overrides")

    assert process.returncode == 1, f"{jsx} passed\n{process.stdout}"
    assert f"{HERO_FILE}:{entry}" in process.stdout


@pytest.mark.parametrize(
    "source",
    [
        'const CARD = "w-full bg-zinc-800";\n\nexport const Demo = () => <Modal.Body className={CARD} />;\n',
        'const STYLES = { body: "bg-zinc-800" };\n\nexport const Demo = () => <Modal.Body className={STYLES.body} />;\n',
        'const CARD = "bg-zinc-800";\n\nexport const Demo = () => <Modal.Body className={`w-full ${CARD}`} />;\n',
        'import { CARD } from "./styles";\n\nexport const Demo = () => <Modal.Body className={CARD} />;\n',
    ],
)
def test_a_heroui_override_held_in_a_constant_fails(tmp_path: Path, source: str) -> None:
    repo = _repo(tmp_path)
    _add_text(repo, "apps/web/src/features/demo/styles.ts", 'export const CARD = "bg-zinc-800";\n')
    _add_text(repo, HERO_FILE, 'import { Modal } from "@heroui/react";\n' + source)

    process = _run(repo, "heroui-style-overrides")

    assert process.returncode == 1, process.stdout
    assert f"{HERO_FILE}:Modal.Body:bg-zinc-800" in process.stdout


def test_a_variant_slot_call_is_not_an_override(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _add_text(
        repo,
        HERO_FILE,
        'import { Tabs } from "@heroui/react";\n'
        'import { tabsVariants } from "@/components/shared/tabsVariants";\n\n'
        'const tabs = tabsVariants({ variant: "solid" });\n\n'
        'export const Demo = () => <Tabs.List className={tabs.tabList({ className: "w-full" })} />;\n',
    )

    process = _run(repo, "heroui-style-overrides")

    assert process.returncode == 0, process.stdout


def test_an_aliased_heroui_import_is_still_checked(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _add_text(
        repo,
        HERO_FILE,
        _hero_component(
            '<HeroButton className="rounded-lg">x</HeroButton>', "Button as HeroButton"
        ),
    )

    process = _run(repo, "heroui-style-overrides")

    assert process.returncode == 1, process.stdout
    assert f"{HERO_FILE}:Button:rounded-lg" in process.stdout


WRAPPER_FILE = "apps/web/src/components/shared/GaiaThing.tsx"


@pytest.mark.parametrize(
    "wrapper",
    [
        "export function GaiaThing({ className, ...props }) {\n"
        "  return <Button className={shapeVariants({ className })} {...props} />;\n}\n",
        "export function GaiaThing(props) {\n  return <Chip {...props} />;\n}\n",
        "export function GaiaThing({ className }) {\n"
        "  return <NextLink className={buttonVariants({ className })} />;\n}\n",
    ],
)
def test_a_gaia_wrapper_is_checked_like_heroui(tmp_path: Path, wrapper: str) -> None:
    repo = _repo(tmp_path)
    _add_text(
        repo,
        WRAPPER_FILE,
        'import { Button, Chip } from "@heroui/react";\n'
        'import { buttonVariants } from "./buttonVariants";\n'
        'import { shapeVariants } from "./shape";\n' + wrapper,
    )
    _add_text(
        repo,
        HERO_FILE,
        'import { GaiaThing } from "@/components/shared/GaiaThing";\n\n'
        'export const Demo = () => <GaiaThing className="text-zinc-300 w-full" />;\n',
    )

    process = _run(repo, "heroui-style-overrides")

    assert process.returncode == 1, process.stdout
    assert f"{HERO_FILE}:GaiaThing:text-zinc-300" in process.stdout
    assert "GaiaThing:w-full" not in process.stdout


def test_a_shared_component_that_keeps_its_classname_is_not_a_wrapper(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _add_text(
        repo,
        WRAPPER_FILE,
        'import { Button } from "@heroui/react";\n'
        "export function GaiaThing({ className }) {\n"
        '  return <div className={className}><Button variant="ghost">x</Button></div>;\n}\n',
    )
    _add_text(
        repo,
        HERO_FILE,
        'import { GaiaThing } from "@/components/shared/GaiaThing";\n\n'
        'export const Demo = () => <GaiaThing className="bg-zinc-800" />;\n',
    )

    process = _run(repo, "heroui-style-overrides")

    assert process.returncode == 0, process.stdout


@pytest.mark.parametrize(
    "jsx",
    [
        '<Button className="w-full h-10 min-w-0 max-w-sm mt-2 flex grid gap-2 order-1 self-end justify-between items-center">x</Button>',
        '<Chip className="text-sm border border-2 border-dashed">x</Chip>',
        '<Kbd className="text-3xs">C</Kbd>',
        '<Chip className="text-2xs">x</Chip>',
        "<Button style={{ width: 20, marginTop: 4 }}>x</Button>",
        '<div className="bg-zinc-800 rounded-xl p-4">x</div>',
    ],
)
def test_layout_and_non_heroui_elements_pass(tmp_path: Path, jsx: str) -> None:
    repo = _repo(tmp_path)
    _add_text(repo, HERO_FILE, _hero_component(jsx))

    process = _run(repo, "heroui-style-overrides")

    assert process.returncode == 0, process.stdout


def test_a_component_not_from_heroui_is_not_checked(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _add_text(
        repo,
        HERO_FILE,
        'import { Button } from "@/components/ui/button";\n\n'
        'export const Demo = () => <Button className="bg-zinc-800 rounded-xl">x</Button>;\n',
    )

    process = _run(repo, "heroui-style-overrides")

    assert process.returncode == 0, process.stdout


# ---------------------------------------------------------------------------
# heroui-usage: v3 APIs only, controls with their parts, GAIA wrappers over bare HeroUI
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ('import { Button } from "@heroui/button";\n', "import from @heroui/button"),
        ('import { cn } from "@heroui/theme";\n', "import from @heroui/theme"),
        ('import { useDisclosure } from "@heroui/react";\n', "useDisclosure from @heroui"),
        ('import { HeroUIProvider } from "@heroui/system";\n', "HeroUIProvider from @heroui"),
        (_hero_component("<Chip classNames={{ base: 'x' }}>x</Chip>"), "<Chip classNames>"),
        (_hero_component('<Chip labelPlacement="outside">x</Chip>'), "<Chip labelPlacement>"),
        (
            _hero_component('<Modal.Dialog variant={open ? "underlined" : "primary"} />'),
            'variant="underlined"',
        ),
        (_hero_component("<Button>x</Button>"), "<Button>: use GaiaButton"),
        (_hero_component("<Select.Value />", "Select"), "<Select.Value>: use GaiaSelectValue"),
        (
            _hero_component('<ListBox.Item id="a">a</ListBox.Item>', "ListBox"),
            "<ListBox.Item>: use GaiaListBoxItem",
        ),
        (
            _hero_component("<Switch isSelected />", "Switch"),
            "<Switch />: render its Switch.Control",
        ),
        (_hero_component("<Checkbox />", "Checkbox"), "<Checkbox />: render its Checkbox.Control"),
        (
            _hero_component("<Switch isSelected><span>All-day</span></Switch>", "Switch"),
            "<Switch>: render its Switch.Control",
        ),
        (
            _hero_component(
                '<Table.Header><Table.Column id="a">A</Table.Column></Table.Header>', "Table"
            ),
            "<Table.Column>: mark one column isRowHeader",
        ),
        (
            'import { GaiaButton } from "@/components/shared/GaiaButton";\n\n'
            "export const Demo = () => <GaiaButton isIconOnly><svg /></GaiaButton>;\n",
            "isIconOnly button without aria-label",
        ),
        (_hero_component("<B />", "Button as B"), "<Button>: use GaiaButton"),
        (
            _hero_component(
                '<Accordion.Panel className="py-2 text-sm">x</Accordion.Panel>', "Accordion"
            ),
            '<Accordion.Panel className="py-2">: it keeps this when collapsed',
        ),
        (_hero_component('<Chip variant="flat">x</Chip>'), '<Chip variant="flat">'),
        (
            _hero_component(
                "<Tooltip><div>x</div><Tooltip.Content>t</Tooltip.Content></Tooltip>", "Tooltip"
            ),
            "<Tooltip> around <div>: it never receives React Aria's trigger props",
        ),
        (
            'import { Tooltip } from "@heroui/react";\n'
            'import Link from "next/link";\n\n'
            'export const Demo = () => <Tooltip><Link href="/">x</Link><Tooltip.Content>t</Tooltip.Content></Tooltip>;\n',
            "<Tooltip> around <Link>",
        ),
        (
            _hero_component(
                '<Tooltip><Tooltip.Trigger className="contents"><i /></Tooltip.Trigger></Tooltip>',
                "Tooltip",
            ),
            '<Tooltip.Trigger className="contents">',
        ),
        (
            _hero_component('<Modal.Body className="gap-6 pb-6">x</Modal.Body>', "Modal"),
            '<Modal.Body className="gap-6">: the gap does nothing',
        ),
    ],
)
def test_a_heroui_usage_error_fails(tmp_path: Path, source: str, message: str) -> None:
    repo = _repo(tmp_path)
    _add_text(repo, HERO_FILE, source)

    process = _run(repo, "heroui-usage")

    assert process.returncode == 1, f"{source} passed\n{process.stdout}"
    assert message in process.stdout


@pytest.mark.parametrize(
    "button_prop",
    [
        "isLoading",
        "onClick={go}",
        'radius="full"',
    ],
)
def test_a_v2_button_prop_fails_even_inside_gaia_button(tmp_path: Path, button_prop: str) -> None:
    repo = _repo(tmp_path)
    _add_text(
        repo,
        "apps/web/src/components/shared/GaiaButton.tsx",
        _hero_component(f"<Button {button_prop}>x</Button>", "Button"),
    )

    process = _run(repo, "heroui-usage")

    assert process.returncode == 1, process.stdout
    assert f"<Button {button_prop.split('=')[0]}>" in process.stdout
    assert "use GaiaButton" not in process.stdout


def _button_component(jsx: str) -> str:
    return (
        'import { Search01Icon } from "@icons";\n'
        'import { GaiaButton } from "@/components/shared/GaiaButton";\n'
        'import { LinkButton } from "@/components/shared/LinkButton";\n'
        'import { Button } from "@/components/ui/button";\n'
        f"export const A = () => {jsx};\n"
    )


@pytest.mark.parametrize(
    ("jsx", "message"),
    [
        (
            '<a className="flex items-center rounded-xl bg-void px-4 text-on-dark">GitHub</a>',
            "<a> dressed as a button",
        ),
        (
            '<button className="inline-flex rounded-lg border border-line-strong px-3">Go</button>',
            "<button> dressed as a button",
        ),
        ("<Button>Go</Button>", "<Button> from components/ui/button"),
        (
            '<GaiaButton><Search01Icon className="size-4 text-accent" />Find</GaiaButton>',
            "<Search01Icon> sets text-accent inside a button",
        ),
        (
            '<LinkButton href="/"><Search01Icon color="#fff" />Find</LinkButton>',
            '<Search01Icon> sets color="#fff" inside a button',
        ),
        (
            '<GaiaButton><Search01Icon className={on ? "text-danger" : ""} />Find</GaiaButton>',
            "<Search01Icon> sets text-danger inside a button",
        ),
        ('<GaiaButton variant="nav">Row</GaiaButton>', "a nav variant outside the sidebar"),
        ("<p>No pins found</p>", '"No pins found" written by hand: use EmptyState'),
        (
            '<GaiaButton variant="default-soft" tone="accent">New</GaiaButton>',
            "a grey button with blue words",
        ),
        (
            "<div><GaiaButton>Save</GaiaButton><GaiaButton>Send</GaiaButton></div>",
            "two main buttons side by side",
        ),
    ],
)
def test_a_button_that_drifts_from_the_one_look_fails(
    tmp_path: Path, jsx: str, message: str
) -> None:
    repo = _repo(tmp_path)
    _add_text(repo, HERO_FILE, _button_component(jsx))

    process = _run(repo, "heroui-usage")

    assert process.returncode == 1, f"{jsx} passed\n{process.stdout}"
    assert message in process.stdout


@pytest.mark.parametrize(
    "jsx",
    [
        '<button className="flex w-full items-center rounded-xl bg-control px-3">A row</button>',
        '<a className="flex flex-col rounded-3xl bg-card px-4">A card</a>',
        "<Trigger asChild><Button>+</Button></Trigger>",
        '<GaiaButton><Search01Icon className="size-4" />Find</GaiaButton>',
        '<GaiaButton isIconOnly aria-label="Like"><Search01Icon className={on ? "text-danger" : ""} /></GaiaButton>',
        '<div><GaiaButton variant="default-soft">No</GaiaButton><GaiaButton>Yes</GaiaButton></div>',
    ],
)
def test_the_one_button_look_and_rows_and_cards_pass(tmp_path: Path, jsx: str) -> None:
    repo = _repo(tmp_path)
    _add_text(repo, HERO_FILE, _button_component(jsx))

    process = _run(repo, "heroui-usage")

    assert process.returncode == 0, process.stdout


def test_a_sidebar_row_drawn_as_a_button_fails(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    row = '<GaiaButton variant="{}" className="justify-start"><ChatIcon className="text-accent" /></GaiaButton>'
    sidebar = "apps/web/src/components/layout/sidebar/Rows.tsx"
    _add_text(repo, sidebar, _button_component(row.format("default-soft")))

    drawn_as_a_button = _run(repo, "heroui-usage")
    _add_text(repo, sidebar, _button_component(row.format("nav-active")))
    drawn_as_a_row = _run(repo, "heroui-usage")

    assert drawn_as_a_button.returncode == 1, drawn_as_a_button.stdout
    assert "a sidebar row drawn as a button" in drawn_as_a_button.stdout
    assert drawn_as_a_row.returncode == 0, drawn_as_a_row.stdout


def test_v3_usage_and_each_wrapper_in_its_own_file_pass(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _add_text(
        repo,
        HERO_FILE,
        'import { Accordion, Chip, Modal, Switch, Tooltip } from "@heroui/react";\n'
        'import { buttonVariants } from "@heroui/styles";\n'
        'import { Focusable } from "react-aria-components";\n'
        'import { GaiaButton } from "@/components/shared/GaiaButton";\n'
        'import { LinkButton } from "@/components/shared/LinkButton";\n'
        "export const A = () => (\n"
        "  <>\n"
        "  <Tooltip><GaiaButton>x</GaiaButton><Tooltip.Content>t</Tooltip.Content></Tooltip>\n"
        '  <Tooltip><LinkButton href="/">x</LinkButton><Tooltip.Content>t</Tooltip.Content></Tooltip>\n'
        "  <Tooltip><Focusable><button /></Focusable><Tooltip.Content>t</Tooltip.Content></Tooltip>\n"
        "  <Tooltip><Tooltip.Trigger><span>i</span></Tooltip.Trigger><Tooltip.Content>t</Tooltip.Content></Tooltip>\n"
        '  <GaiaButton variant="primary" isPending onPress={go}>x</GaiaButton>\n'
        '  <Chip variant="soft" color="accent">x</Chip>\n'
        "  <Switch><Switch.Control><Switch.Thumb /></Switch.Control></Switch>\n"
        '  <Accordion.Panel className="text-sm"><div className="py-2">x</div></Accordion.Panel>\n'
        '  <Modal.Body className="flex flex-col gap-6">x</Modal.Body>\n'
        '  <button onClick={go} color="red" type="button" />\n'
        "  </>\n"
        ");\n",
    )
    _add_text(
        repo,
        "apps/web/src/components/shared/GaiaListBoxItem.tsx",
        _hero_component("<ListBox.Item>x<ListBox.ItemIndicator /></ListBox.Item>", "ListBox"),
    )

    process = _run(repo, "heroui-usage")

    assert process.returncode == 0, process.stdout


# ---------------------------------------------------------------------------
# claude-view-symlink: .claude/skills and .claude/rules are views of .agents/*,
# never copies
# ---------------------------------------------------------------------------


def _views_repo(tmp_path: Path) -> Path:
    repo = _repo(tmp_path)
    _add_text(repo, ".agents/skills/demo/SKILL.md", "# demo\n")
    _add_text(repo, ".agents/rules/general.md", "# rules\n")
    (repo / ".claude").mkdir()
    for view in ("skills", "rules"):
        (repo / f".claude/{view}").symlink_to(f"../.agents/{view}")
    return repo


def test_claude_view_symlink_passes_on_the_symlinks(tmp_path: Path) -> None:
    repo = _views_repo(tmp_path)

    process = _run(repo, "claude-view-symlink")

    assert process.returncode == 0, process.stderr


@pytest.mark.parametrize("view", ["skills"])
def test_claude_view_symlink_fails_on_a_copied_directory(tmp_path: Path, view: str) -> None:
    repo = _views_repo(tmp_path)
    (repo / f".claude/{view}").unlink()
    shutil.copytree(repo / f".agents/{view}", repo / f".claude/{view}")

    process = _run(repo, "claude-view-symlink")

    assert process.returncode == 1
    assert "is a real directory, not a symlink" in process.stderr


def test_claude_view_symlink_fails_when_it_points_elsewhere(tmp_path: Path) -> None:
    repo = _views_repo(tmp_path)
    (repo / "other").mkdir()
    (repo / ".claude/skills").unlink()
    (repo / ".claude/skills").symlink_to("../other")

    process = _run(repo, "claude-view-symlink")

    assert process.returncode == 1
    assert "not .agents/skills" in process.stderr


@pytest.mark.parametrize(
    "missing",
    [".claude/skills", ".agents/skills"],
)
def test_claude_view_symlink_fails_when_either_end_is_missing(tmp_path: Path, missing: str) -> None:
    repo = _views_repo(tmp_path)
    target = repo / missing
    if target.is_symlink():
        target.unlink()
    else:
        shutil.rmtree(target)

    process = _run(repo, "claude-view-symlink")

    assert process.returncode == 1


# ---------------------------------------------------------------------------
# A checkout with no node_modules: a fresh worktree, before `pnpm install`
# ---------------------------------------------------------------------------


def _run_uninstalled(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run a copy of checks.mjs that sits in `repo`, where no node_modules resolves."""
    shutil.copytree(
        REPO_ROOT / "scripts" / "ci",
        repo / "scripts" / "ci",
        ignore=shutil.ignore_patterns("tests", "__pycache__"),
    )
    assert NODE is not None
    return subprocess.run(
        [NODE, str(repo / "scripts" / "ci" / "checks.mjs"), *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
        env={"PATH": os.environ["PATH"], "CHANGED_FILES": ""},
    )


def test_bot_handles_runs_before_node_modules_is_installed(tmp_path: Path) -> None:
    """Regression: this always-run commit hook crashed every commit in a fresh worktree."""
    repo = _handles_repo(tmp_path)
    _add_text(repo, "README.md", "[WhatsApp](https://wa.me/12038429512)\n")

    process = _run_uninstalled(repo, "bot-handles")

    assert process.returncode == 0, process.stderr


def test_a_check_that_needs_node_modules_names_the_install_command(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _add_text(repo, "src/a.ts", "export const a = 1;\n")

    process = _run_uninstalled(repo, "doc-comments", "src/a.ts")

    assert process.returncode == 1
    assert process.stderr.strip().splitlines() == [
        "❌ checks.mjs doc-comments: node_modules is not installed in this checkout. "
        "Run: pnpm install --frozen-lockfile"
    ]


def _block(name: str) -> str:
    """Return a function long and varied enough for jscpd to call a copy of it a clone."""
    body = "\n".join(
        f"  const step{i} = input.items.filter((item) => item.weight > {i}).map((item) => item.label + '{name}{i}');"
        for i in range(30)
    )
    return f"export function {name}(input: {{ items: {{ weight: number; label: string }}[] }}) {{\n{body}\n  return step0;\n}}\n"


def _worktree_excluding_context(tmp_path: Path) -> Path:
    """Return a detached worktree of a repo whose .git/info/exclude hides .context/ and zscratch/."""
    main = tmp_path / "main"
    main.mkdir()
    _repo(main)
    (main / "config").mkdir()
    shutil.copy(REPO_ROOT / "config" / ".jscpd.json", main / "config" / ".jscpd.json")
    subprocess.run(["git", "add", "config"], cwd=main, check=True)
    subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "base"],
        cwd=main,
        check=True,
    )
    subprocess.run(
        ["git", "update-ref", "refs/remotes/origin/master", "HEAD"], cwd=main, check=True
    )
    (main / ".git" / "info" / "exclude").write_text(".context/\nzscratch/\n")
    # A worktree's .git is a file, so jscpd cannot read the shared info/exclude.
    repo = tmp_path / "worktree"
    subprocess.run(["git", "worktree", "add", "-q", "--detach", str(repo)], cwd=main, check=True)
    return repo


def _write(repo: Path, rel: str, content: str, *, stage: bool) -> None:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    if stage:
        subprocess.run(["git", "add", rel], cwd=repo, check=True)


def test_duplication_ignores_a_scratch_copy_git_excludes(tmp_path: Path) -> None:
    """Regression: in a git worktree, a scratch copy excluded via .git/info/exclude read as a clone of the file it copied (12.7% on a clean stack)."""
    repo = _worktree_excluding_context(tmp_path)
    _write(repo, "src/feature.ts", _block("feature"), stage=True)
    _write(repo, ".context/tmp/feature.ts", _block("feature"), stage=False)

    result = _run(repo, "duplication")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "(0/" in result.stdout, result.stdout


def test_duplication_still_reports_a_shipped_clone_beside_an_excluded_copy(
    tmp_path: Path,
) -> None:
    """An excluded copy must not become jscpd's reference source and hide a clone between two shipped files."""
    repo = _worktree_excluding_context(tmp_path)
    _write(repo, "src/a.ts", _block("feature"), stage=True)
    _write(repo, "src/b.ts", _block("feature"), stage=True)
    # jscpd re-points a clone at a later-scanned copy, so this one must sort after src/.
    _write(repo, "zscratch/copy.ts", _block("feature"), stage=False)

    result = _run(repo, "duplication")

    assert result.returncode == 1, result.stdout + result.stderr
    assert "(0/" not in result.stdout, result.stdout
    assert "src/a.ts" in result.stdout and "src/b.ts" in result.stdout, result.stdout


@pytest.mark.parametrize("beside", ["docs.md", "src/other.ts"])
def test_duplication_reads_the_language_of_every_changed_file(tmp_path: Path, beside: str) -> None:
    """Only the changed languages are scanned, so a Python clone beside a TypeScript edit still counts."""
    repo = _worktree_excluding_context(tmp_path)
    body = "\n".join(f"    value_{n} = compute_{n}(first, second, {n})" for n in range(30))
    for name in ("a", "b"):
        _write(repo, f"src/{name}.py", f"def run(first, second):\n{body}\n", stage=True)
    _write(repo, beside, "export const other = 1;\n", stage=True)

    result = _run(repo, "duplication")

    assert result.returncode == 1, result.stdout + result.stderr
    assert "src/a.py" in result.stdout and "src/b.py" in result.stdout, result.stdout


@pytest.mark.parametrize("extension", ["mjs", "cts"])
def test_duplication_reads_a_module_script_beside_a_python_edit(
    tmp_path: Path, extension: str
) -> None:
    """The Python file alone decided the languages, so a clone in two .mjs files was never looked for."""
    repo = _worktree_excluding_context(tmp_path)
    for name in ("a", "b"):
        _write(repo, f"src/{name}.{extension}", _block("feature"), stage=True)
    _write(repo, "src/other.py", "OTHER = 1\n", stage=True)

    result = _run(repo, "duplication")

    assert result.returncode == 1, result.stdout + result.stderr
    assert f"src/a.{extension}" in result.stdout, result.stdout


@pytest.mark.parametrize("check", ["dead-code", "circular", "duplicates"])
def test_a_check_that_reads_scripts_is_handed_every_kind_of_script(check: str) -> None:
    """Handed only the .ts and .py of a change, each judged it without the .mjs changed with them."""
    target = json.loads((REPO_ROOT / "tools/ci/project.json").read_text())["targets"][check]
    kinds = {"ts", "tsx", "mts", "cts", "js", "jsx", "mjs", "cjs"}
    named = " ".join(i for i in target["inputs"] if isinstance(i, str) and "**/*.{" in i)
    assert kinds <= set(re.findall(r"\w+", named))
    command = target["options"]["command"]
    if "changes.sh" in command:
        assert kinds <= set(re.findall(r"\w+", command))


def test_a_constant_named_twice_keeps_the_one_read_last(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _add_text(
        repo,
        HERO_FILE,
        'import { Modal } from "@heroui/react";\n'
        "const make = () => {\n"
        '  const classes = "flex";\n  return classes;\n'
        '}, classes = "bg-red-500";\n'
        "export const View = () => <Modal className={classes} />;\n",
    )
    process = _run(repo, "heroui-style-overrides")
    assert process.returncode == 1, process.stdout + process.stderr
    assert "bg-red-500" in process.stdout + process.stderr


def test_an_import_written_with_an_escape_is_still_checked(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _add_text(
        repo,
        HERO_FILE,
        'import { Modal } from "\\x40heroui/react";\n'
        'export const View = () => <Modal className="bg-red-500" />;\n',
    )
    process = _run(repo, "heroui-style-overrides")
    assert process.returncode == 1, process.stdout + process.stderr


def test_types_of_a_document_another_run_replaced_are_generated_again(tmp_path: Path) -> None:
    """Recorded as current, types of the old document stood beside the new one until the next change."""
    repo = _repo_beside_stubs(tmp_path)
    for name in ("package.json", "pnpm-lock.yaml"):
        _commit(repo, f"tools/api-codegen/{name}", "{}")
    _commit(repo, OPENAPI_JSON, '{"paths": {}}')
    _commit(repo, GENERATED_TYPES, "export interface paths {}\n")
    env = _stub_generators(tmp_path, '{"paths": {}}', "export interface paths {}\n")
    del env["GAIA_OPENAPI_TS"]
    codegen = tmp_path / "bin" / "openapi-typescript"
    log = tmp_path / "rec" / "codegen.log"
    plain = codegen.read_text()
    codegen.write_text(
        plain + f"\nprintf '%s' '{{\"paths\": {{\"/new\": {{}}}}}}' > {OPENAPI_JSON}\n"
    )

    _run_env(repo, env, "api-schema")
    installed = repo / "tools/api-codegen/node_modules/.bin/openapi-typescript"
    installed.write_text(plain)
    env["FAKE_OPENAPI"] = '{"paths": {"/new": {}}}'
    _run_env(repo, env, "api-schema")
    assert len(log.read_text().splitlines()) == 2

    # Nothing changed since: now they are current.
    _run_env(repo, env, "api-schema")
    assert len(log.read_text().splitlines()) == 2
