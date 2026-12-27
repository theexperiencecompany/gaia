import pytest

from app.utils.bash_command import _split_commands, describe_bash_command, summarize_bash_failure


@pytest.mark.parametrize(
    ("command", "program", "running", "ran"),
    [
        ("npm install", "npm", "Running npm install", "Ran npm install"),
        ("git status", "git", "Running git status", "Ran git status"),
        ("python script.py --flag", "python", "Running python script.py", "Ran python script.py"),
        ("ls", "ls", "Looking through files", "Looked through files"),
        ("grep -rn TODO src", "grep", "Looking through files", "Looked through files"),
        ("head -n 20 docs/a.md", "head", "Reading a.md", "Read a.md"),
        ('cat "docs/a b.md" c.md', "cat", "Reading 2 files", "Read 2 files"),
        (
            "cat /workspace/gaia-tasks/rivals-8e05/canvas.md",
            "cat",
            "Reading the task's notes",
            "Read the task's notes",
        ),
        ("tail -n +5 x.log 2>/dev/null", "tail", "Reading x.log", "Read x.log"),
        # What also writes, deletes or runs something is never called looking.
        ("cat <<EOF", "cat", "Running cat EOF", "Ran cat EOF"),
        ("cat a.md > b.md", "cat", "Running cat a.md", "Ran cat a.md"),
        ("find . -name x -delete", "find", "Running find .", "Ran find ."),
        ("cd /workspace", "cd", "Changing directory", "Changed directory"),
        ("cd x && npm test", "npm", "Running npm test", "Ran npm test"),
        ("cd a/b; cd ..; git log --oneline", "git", "Running git log", "Ran git log"),
        ("FOO=1 BAR=2 node build.js", "node", "Running node build.js", "Ran node build.js"),
        ("sudo apt-get install -y jq", "apt-get", "Running apt-get install", "Ran apt-get install"),
        ("sudo -u deploy docker ps", "docker", "Running docker ps", "Ran docker ps"),
        ("export A=1 && pnpm run build", "pnpm", "Running pnpm run build", "Ran pnpm run build"),
        ("/usr/bin/git diff", "git", "Running git diff", "Ran git diff"),
        ("./node_modules/.bin/vitest run", "vitest", "Running vitest run", "Ran vitest run"),
        ("cat log.txt | grep error | wc -l", "cat", "Reading log.txt", "Read log.txt"),
        ("curl -sS https://x.dev | jq .", "curl", "x.dev", "x.dev"),
        ('echo "a && b" && git push', "echo", 'Running echo "a && b"', 'Ran echo "a && b"'),
        ("cd app\nnpm test", "npm", "Running npm test", "Ran npm test"),
        ("cd app\n\nnpm test 2>&1 | tail", "npm", "Running npm test", "Ran npm test"),
        ('git commit -m "wip', "git", "Running git commit", "Ran git commit"),
    ],
)
def test_reads_the_program_and_titles(command: str, program: str, running: str, ran: str) -> None:
    description = describe_bash_command(command)
    assert description.program == program
    assert description.running_title == running
    assert description.ran_title == ran


@pytest.mark.parametrize(
    ("command", "tool"),
    [
        ("npx vitest run", "vitest"),
        ("pnpm dlx create-next-app", "create-next-app"),
        ("pnpm exec biome check", "biome"),
        ("bunx prettier --write .", "prettier"),
        ("uvx ruff check", "ruff"),
        ("uv run pytest -q", "pytest"),
        ("python -m pytest tests", "pytest"),
        ("npm exec -- eslint .", "eslint"),
        ("uv sync", "uv"),
        ("npm run build", "npm"),
    ],
)
def test_icon_program_is_the_tool_a_launcher_starts(command: str, tool: str) -> None:
    assert describe_bash_command(command).icon_program == tool


def test_a_launcher_keeps_its_own_program_for_the_title() -> None:
    description = describe_bash_command("npx vitest run")
    assert description.program == "npx"
    assert description.running_title == "Running npx vitest"


@pytest.mark.parametrize("command", ["   ", "", "FOO=1"])
def test_a_command_that_runs_nothing_has_no_program(command: str) -> None:
    description = describe_bash_command(command)
    assert description.program is None
    assert description.icon_program is None
    assert description.running_title == "Running a command"
    assert description.ran_title == "Ran a command"


@pytest.mark.parametrize(
    ("command", "method", "target", "path"),
    [
        ("curl https://api.github.com/user", "GET", "api.github.com", "/user"),
        ("curl -X POST https://api.example.com/v1/items", "POST", "api.example.com", "/v1/items"),
        (
            "curl --request PATCH https://api.example.com/items/3",
            "PATCH",
            "api.example.com",
            "/items/3",
        ),
        ("curl -XDELETE https://api.example.com/items/3", "DELETE", "api.example.com", "/items/3"),
        ("curl -d 'name=x' https://api.example.com/items", "POST", "api.example.com", "/items"),
        (
            "curl --json '{\"a\":1}' https://api.example.com/items",
            "POST",
            "api.example.com",
            "/items",
        ),
        ("curl -X GET -d x https://api.example.com/items", "GET", "api.example.com", "/items"),
        (
            "curl -H 'Accept: application/json' -o out.json https://api.example.com/a",
            "GET",
            "api.example.com",
            "/a",
        ),
        ("curl -sS -L https://api.example.com/a?token=secret&x=1", "GET", "api.example.com", "/a"),
        ("curl --url https://api.example.com/b", "GET", "api.example.com", "/b"),
        ("curl 'https://api.example.com/quoted?key=abc'", "GET", "api.example.com", "/quoted"),
        ("curl http://localhost:3000/health", "GET", "localhost:3000", "/health"),
        ("wget https://example.com/file.zip", "GET", "example.com", "/file.zip"),
        ("wget --post-data='a=1' https://example.com/submit", "POST", "example.com", "/submit"),
        ("wget --method=PUT https://example.com/item", "PUT", "example.com", "/item"),
        ("http POST api.example.com/users name=ana", "POST", "api.example.com", "/users"),
        ("http api.example.com/users", "GET", "api.example.com", "/users"),
        ("http DELETE https://api.example.com/users/9", "DELETE", "api.example.com", "/users/9"),
        ("https --json PUT api.example.com/x a=1", "PUT", "api.example.com", "/x"),
        ("xh PATCH api.example.com/y", "PATCH", "api.example.com", "/y"),
        ("xh api.example.com/z token==abc", "POST", "api.example.com", "/z"),
        ("FOO=1 curl -X DELETE https://api.example.com/d", "DELETE", "api.example.com", "/d"),
        ("cd app && curl -X PUT https://api.example.com/e", "PUT", "api.example.com", "/e"),
    ],
)
def test_reads_an_http_request(command: str, method: str, target: str, path: str) -> None:
    description = describe_bash_command(command)
    assert description.http is not None
    assert (description.http.method, description.http.host, description.http.target) == (
        method,
        target.split(":")[0],
        f"{target}{path}",
    )
    assert description.running_title == description.ran_title == f"{target}{path}"


def test_an_unresolved_url_stays_as_typed_without_its_query_and_has_no_host() -> None:
    http = describe_bash_command('curl "$API/user?key=secret"').http
    assert http is not None
    assert (http.method, http.host, http.target) == ("GET", None, "$API/user")


def test_a_client_run_that_names_no_url_is_titled_as_the_program() -> None:
    description = describe_bash_command("curl --version")
    assert description.http is None
    assert description.ran_title == "Ran curl"


def test_a_file_or_header_value_is_not_taken_for_the_url() -> None:
    http = describe_bash_command("curl -o report.json -H 'X-A: b' https://h.io/r").http
    assert http is not None
    assert (http.method, http.host, http.target) == ("GET", "h.io", "h.io/r")


@pytest.mark.parametrize("command", ["npm test", "cd app"])
def test_a_non_http_program_has_no_http_description(command: str) -> None:
    assert describe_bash_command(command).http is None


@pytest.mark.parametrize(
    ("output", "summary"),
    [
        ("exit_code: 1\n\nstderr:\nboom\nmore", "boom"),
        ("exit_code: 1\n\nstdout:\nhi\n\nstderr:\n\n  bad thing  \n", "bad thing"),
        ("Error: sandbox unavailable", "Error: sandbox unavailable"),
        ("exit_code: 2\n\nstdout:\nonly stdout line", "only stdout line"),
        ("exit_code: 1", ""),
        ("", ""),
    ],
)
def test_failure_summary_is_the_first_error_line(output: str, summary: str) -> None:
    assert summarize_bash_failure(output) == summary


@pytest.mark.parametrize(
    ("line", "commands"),
    [
        ("a b && c", [["a", "b"], ["c"]]),
        ("a; b\nc | d", [["a"], ["b"], ["c"], ["d"]]),
        ("cmd 2> err.log", [["cmd", "2>", "err.log"]]),
        ("cmd > out", [["cmd", ">", "out"]]),
        ("cmd 12>&1 x", [["cmd", "12>&", "1", "x"]]),
        ("cmd x2 > out", [["cmd", "x2", ">", "out"]]),
        ("echo \"a;b\" 'c|d'", [["echo", '"a;b"', "'c|d'"]]),
        ('git commit -m "wip', [["git", "commit", "-m", '"wip']]),
        ("&& a", [["a"]]),
    ],
)
def test_a_shell_line_splits_into_commands_of_raw_words(
    line: str, commands: list[list[str]]
) -> None:
    assert _split_commands(line) == commands


@pytest.mark.parametrize(
    ("command", "program"),
    [
        ("sudo -E ls", "ls"),
        ("FOO=1 sudo ls", "ls"),
        ("FOO=1 BAR=2 nohup node x.js", "node"),
        ("sudo -E -H ls", "ls"),
        ("nice -n 5 ls", "ls"),
        ("timeout 10 curl https://x.dev", "curl"),
        ("timeout 2.5m curl https://x.dev", "curl"),
        ("timeout -k 5 10 git status", "git"),
        ("timeout git status", "git"),
        ("time 5 ls", "5"),
        ("env -u HOME -C /tmp make", "make"),
    ],
)
def test_wrappers_and_their_flags_are_skipped_to_the_program_that_runs(
    command: str, program: str
) -> None:
    assert describe_bash_command(command).program == program


@pytest.mark.parametrize("command", ["sudo -E", "sudo -u", "timeout", "timeout -k"])
def test_a_wrapper_with_nothing_after_it_runs_no_program(command: str) -> None:
    assert describe_bash_command(command).program is None


@pytest.mark.parametrize(
    ("command", "icon"),
    [
        ("python -m", "python"),
        ("python3 -m pytest", "pytest"),
        ("uv tool", "uv"),
        ("uv run", "uv"),
        ("npx", "npx"),
        ("uv tool run ruff check", "ruff"),
    ],
)
def test_a_launcher_with_no_tool_after_it_keeps_its_own_logo(command: str, icon: str) -> None:
    assert describe_bash_command(command).icon_program == icon


@pytest.mark.parametrize(
    ("command", "target"),
    [
        ("curl https://x.dev/", "x.dev"),
        ("curl https://x.dev", "x.dev"),
        ("curl https://x.dev/a/", "x.dev/a/"),
        ("curl https://x.dev:8080/a?b=1", "x.dev:8080/a"),
    ],
)
def test_an_http_target_is_the_host_and_path_without_a_bare_trailing_slash(
    command: str, target: str
) -> None:
    http = describe_bash_command(command).http
    assert http is not None and http.target == target


@pytest.mark.parametrize(
    ("command", "method"),
    [
        ("curl -X DELETE https://x.dev", "DELETE"),
        ("curl -XPUT https://x.dev", "PUT"),
        ("curl --request=PATCH https://x.dev", "PATCH"),
        ("curl --request PATCH https://x.dev", "PATCH"),
        ("curl 2>&1 -X DELETE https://x.dev", "DELETE"),
        ("curl -d x https://x.dev", "POST"),
        ("curl --data=x https://x.dev", "POST"),
        ("curl -dx https://x.dev", "POST"),
        ("curl https://x.dev -X", "GET"),
        ("curl https://x.dev -d", "GET"),
        ("curl https://x.dev", "GET"),
        ("curl -s https://x.dev", "GET"),
    ],
)
def test_a_curls_method_comes_from_its_flags_or_its_body(command: str, method: str) -> None:
    http = describe_bash_command(command).http
    assert http is not None and http.method == method


@pytest.mark.parametrize(
    ("command", "method", "target"),
    [
        ("http POST x.dev/a name=1", "POST", "x.dev/a"),
        ("http x.dev/a name=1", "POST", "x.dev/a"),
        ("http x.dev/a", "GET", "x.dev/a"),
        ("http GET", "GET", "GET"),
    ],
)
def test_an_httpie_request_reads_its_method_from_the_first_word_or_its_items(
    command: str, method: str, target: str
) -> None:
    http = describe_bash_command(command).http
    assert http is not None and (http.method, http.target) == (method, target)


@pytest.mark.parametrize(
    ("command", "host"),
    [
        ("curl localthing api.example.com/v1", "api.example.com"),
        ("curl x https://a.dev/v1", "a.dev"),
    ],
)
def test_the_url_is_the_word_that_looks_like_one(command: str, host: str) -> None:
    http = describe_bash_command(command).http
    assert http is not None and http.host == host


@pytest.mark.parametrize(
    ("command", "icon"),
    [("cd /workspace", "cd"), ("curl https://x.dev", "curl"), ("wget https://x.dev/f", "wget")],
)
def test_a_directory_change_and_an_http_request_keep_their_own_logo(
    command: str, icon: str
) -> None:
    assert describe_bash_command(command).icon_program == icon


def test_a_failure_summary_skips_repeated_stderr_headers() -> None:
    assert summarize_bash_failure("stderr:\nstderr:\nboom") == "boom"
