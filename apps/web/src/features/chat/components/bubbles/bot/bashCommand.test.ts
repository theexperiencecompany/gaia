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
    [
      "curl -sS https://x.dev | jq .",
      "curl",
      "Running curl https://x.dev",
      "Ran curl https://x.dev",
    ],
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
