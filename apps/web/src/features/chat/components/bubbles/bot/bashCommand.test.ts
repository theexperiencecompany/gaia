import { describe, expect, it } from "vitest";
import { describeBashCommand } from "./bashCommand";

describe("describeBashCommand", () => {
  it.each([
    ["npm install", "npm", "Running npm install", "Ran npm install"],
    ["git status", "git", "Running git status", "Ran git status"],
    [
      "python script.py --flag",
      "python",
      "Running python script.py",
      "Ran python script.py",
    ],
    ["ls", "ls", "Running ls", "Ran ls"],
    ["cd /workspace", "cd", "Changing directory", "Changed directory"],
    ["cd x && npm test", "npm", "Running npm test", "Ran npm test"],
    [
      "cd a/b; cd ..; git log --oneline",
      "git",
      "Running git log",
      "Ran git log",
    ],
    [
      "FOO=1 BAR=2 node build.js",
      "node",
      "Running node build.js",
      "Ran node build.js",
    ],
    [
      "sudo apt-get install -y jq",
      "apt-get",
      "Running apt-get install",
      "Ran apt-get install",
    ],
    [
      "sudo -u deploy docker ps",
      "docker",
      "Running docker ps",
      "Ran docker ps",
    ],
    [
      "export A=1 && pnpm run build",
      "pnpm",
      "Running pnpm run build",
      "Ran pnpm run build",
    ],
    ["/usr/bin/git diff", "git", "Running git diff", "Ran git diff"],
    [
      "./node_modules/.bin/vitest run",
      "vitest",
      "Running vitest run",
      "Ran vitest run",
    ],
    [
      "cat log.txt | grep error | wc -l",
      "cat",
      "Running cat log.txt",
      "Ran cat log.txt",
    ],
    ["curl -sS https://x.dev | jq .", "curl", "GET x.dev", "GET x.dev"],
    [
      'echo "a && b" && git push',
      "echo",
      'Running echo "a && b"',
      'Ran echo "a && b"',
    ],
  ])("reads %j as program %s", (command, program, running, ran) => {
    const description = describeBashCommand(command);
    expect(description.program).toBe(program);
    expect(description.runningTitle).toBe(running);
    expect(description.ranTitle).toBe(ran);
  });

  it.each([
    ["npx vitest run", "vitest"],
    ["pnpm dlx create-next-app", "create-next-app"],
    ["pnpm exec biome check", "biome"],
    ["bunx prettier --write .", "prettier"],
    ["uvx ruff check", "ruff"],
    ["uv run pytest -q", "pytest"],
    ["python -m pytest tests", "pytest"],
    ["npm exec -- eslint .", "eslint"],
  ])("resolves the tool %j launches to %s", (command, tool) => {
    expect(describeBashCommand(command).iconProgram).toBe(tool);
  });

  it("keeps the launcher's own program for the title", () => {
    const description = describeBashCommand("npx vitest run");
    expect(description.program).toBe("npx");
    expect(description.runningTitle).toBe("Running npx vitest");
  });

  it("falls back to the program itself when the launched tool is not a program", () => {
    expect(describeBashCommand("uv sync").iconProgram).toBe("uv");
    expect(describeBashCommand("npm run build").iconProgram).toBe("npm");
  });

  it("has no program for an empty or whitespace command", () => {
    const description = describeBashCommand("   ");
    expect(description.program).toBeNull();
    expect(description.runningTitle).toBe("Running a command");
    expect(description.ranTitle).toBe("Ran a command");
  });

  it("has no program for a command that is only environment assignments", () => {
    expect(describeBashCommand("FOO=1").program).toBeNull();
  });
});

describe("describeBashCommand HTTP requests", () => {
  it.each([
    ["curl https://api.github.com/user", "GET", "api.github.com", "/user"],
    [
      "curl -X POST https://api.example.com/v1/items",
      "POST",
      "api.example.com",
      "/v1/items",
    ],
    [
      "curl --request PATCH https://api.example.com/items/3",
      "PATCH",
      "api.example.com",
      "/items/3",
    ],
    [
      "curl -XDELETE https://api.example.com/items/3",
      "DELETE",
      "api.example.com",
      "/items/3",
    ],
    [
      "curl -d 'name=x' https://api.example.com/items",
      "POST",
      "api.example.com",
      "/items",
    ],
    [
      "curl --json '{\"a\":1}' https://api.example.com/items",
      "POST",
      "api.example.com",
      "/items",
    ],
    [
      "curl -X GET -d x https://api.example.com/items",
      "GET",
      "api.example.com",
      "/items",
    ],
    [
      "curl -H 'Accept: application/json' -o out.json https://api.example.com/a",
      "GET",
      "api.example.com",
      "/a",
    ],
    [
      "curl -sS -L https://api.example.com/a?token=secret&x=1",
      "GET",
      "api.example.com",
      "/a",
    ],
    ["curl --url https://api.example.com/b", "GET", "api.example.com", "/b"],
    [
      "curl 'https://api.example.com/quoted?key=abc'",
      "GET",
      "api.example.com",
      "/quoted",
    ],
    ["curl http://localhost:3000/health", "GET", "localhost:3000", "/health"],
    ["wget https://example.com/file.zip", "GET", "example.com", "/file.zip"],
    [
      "wget --post-data='a=1' https://example.com/submit",
      "POST",
      "example.com",
      "/submit",
    ],
    [
      "wget --method=PUT https://example.com/item",
      "PUT",
      "example.com",
      "/item",
    ],
    [
      "http POST api.example.com/users name=ana",
      "POST",
      "api.example.com",
      "/users",
    ],
    ["http api.example.com/users", "GET", "api.example.com", "/users"],
    [
      "http DELETE https://api.example.com/users/9",
      "DELETE",
      "api.example.com",
      "/users/9",
    ],
    ["https --json PUT api.example.com/x a=1", "PUT", "api.example.com", "/x"],
    ["xh PATCH api.example.com/y", "PATCH", "api.example.com", "/y"],
    ["xh api.example.com/z token==abc", "POST", "api.example.com", "/z"],
    [
      "FOO=1 curl -X DELETE https://api.example.com/d",
      "DELETE",
      "api.example.com",
      "/d",
    ],
    [
      "cd app && curl -X PUT https://api.example.com/e",
      "PUT",
      "api.example.com",
      "/e",
    ],
  ])("%s -> %s %s%s", (command, method, target, path) => {
    const expected = `${method} ${target}${path}`;
    expect(describeBashCommand(command).http).toEqual({
      method,
      host: target.split(":")[0],
      target: `${target}${path}`,
    });
    expect(describeBashCommand(command).ranTitle).toBe(expected);
    expect(describeBashCommand(command).runningTitle).toBe(expected);
  });

  it("keeps an unresolved URL as typed, without its query, and no host", () => {
    expect(describeBashCommand('curl "$API/user?key=secret"').http).toEqual({
      method: "GET",
      host: null,
      target: "$API/user",
    });
  });

  it("titles a client run that names no URL as the program, not a request", () => {
    const description = describeBashCommand("curl --version");
    expect(description.http).toBeNull();
    expect(description.ranTitle).toBe("Ran curl");
  });

  it("does not take a file or header value for the URL", () => {
    expect(
      describeBashCommand("curl -o report.json -H 'X-A: b' https://h.io/r")
        .http,
    ).toEqual({ method: "GET", host: "h.io", target: "h.io/r" });
  });

  it("gives a non-HTTP program no http description", () => {
    expect(describeBashCommand("npm test").http).toBeNull();
    expect(describeBashCommand("cd app").http).toBeNull();
  });
});
