"use client";

import type {
  ConnectorTerminal,
  ToolCallsDataEntryData,
} from "@shared/api/generated";

import { ToolCallRow } from "@/features/chat/components/bubbles/bot/ToolCallRow";
import { GalleryCell, GallerySection } from "./GalleryCell";

const GITHUB_ICON =
  "https://www.google.com/s2/favicons?domain=github.com&sz=256";

const LONG_OUTPUT = Array.from(
  { length: 600 },
  (_, line) => `{"id":${line + 1},"name":"repo-${line + 1}","private":false}`,
).join("\n");

function run(
  state: string,
  terminal: Pick<
    ConnectorTerminal,
    "command" | "stdout" | "stderr" | "exit_code"
  > | null,
  argv: string[],
): { state: string; call: ToolCallsDataEntryData } {
  return {
    state,
    call: {
      tool_name: "run_connector",
      tool_category: "github-cli",
      message: "Using GitHub CLI",
      finished_message: "Used GitHub CLI",
      show_category: false,
      tool_call_id: `gallery-${state}`,
      inputs: { connector_id: "github-cli", argv },
      icon_url: GITHUB_ICON,
      integration_name: "GitHub CLI",
      output: "{}",
      ...(terminal && {
        terminal: {
          ...terminal,
          connector_name: "GitHub CLI",
          icon_url: GITHUB_ICON,
        },
      }),
    },
  };
}

const RUNS = [
  run(
    "run with output",
    {
      command: "gh api user",
      stdout: '{\n  "login": "acme-bot",\n  "public_repos": 12\n}\n',
      stderr: "",
      exit_code: 0,
    },
    ["api", "user"],
  ),
  run(
    "failed run, stderr and exit 1",
    {
      command: "gh pr view 9999",
      stdout: "",
      stderr:
        "GraphQL: Could not resolve to a PullRequest with the number of 9999. (repository.pullRequest)\n",
      exit_code: 1,
    },
    ["pr", "view", "9999"],
  ),
  run(
    "very long output",
    {
      command: "gh api repos --paginate",
      stdout: LONG_OUTPUT,
      stderr: "",
      exit_code: 0,
    },
    ["api", "repos", "--paginate"],
  ),
  run("no terminal (an older call)", null, ["api", "user"]),
];

export function ToolRunSection() {
  return (
    <GallerySection
      id="tool-run"
      title="Connector tool-call row"
      note="A run_connector row in the 'Used N tools' group. The command and its scrubbed output show in place; output too long for the row opens whole in a modal."
    >
      <div className="grid gap-6 md:grid-cols-2">
        {RUNS.map(({ state, call }) => (
          <GalleryCell key={state} component="ToolCallRow" state={state}>
            <ToolCallRow call={call} isLast awaitingApproval={false} />
          </GalleryCell>
        ))}
      </div>
    </GallerySection>
  );
}
