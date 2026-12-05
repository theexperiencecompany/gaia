import type { ToolCallsDataEntryData } from "@shared/api/generated";
import type { JSX } from "react";
import { BashProgramTile } from "@/features/chat/components/bubbles/bot/BashProgramTile";
import { BASH_PROGRAM_ICONS } from "@/features/chat/components/bubbles/bot/bashPrograms";
import { GalleryToolCalls } from "./GalleryToolCalls";

const PROGRAMS = Object.keys(BASH_PROGRAM_ICONS);

type HttpDescription = NonNullable<ToolCallsDataEntryData["http"]>;

function bashCall(
  id: string,
  command: string,
  http: HttpDescription,
  output: string,
  exitCode: number,
  failureSummary: string | null = null,
): ToolCallsDataEntryData {
  return {
    tool_name: "bash",
    tool_category: "executor",
    message: http.target,
    finished_message: http.target,
    program: command.split(" ")[0],
    icon_program: command.split(" ")[0],
    http,
    integration_name: null,
    icon_url: null,
    inputs: { command },
    show_category: false,
    tool_call_id: id,
    output,
    exit_code: exitCode,
    failed: failureSummary !== null,
    failure_summary: failureSummary,
  };
}

const API = "api.example.com";

const HTTP_CALLS: ToolCallsDataEntryData[] = [
  bashCall(
    "http-get",
    "curl https://api.github.com/user?per_page=1",
    { method: "GET", host: "api.github.com", target: "api.github.com/user" },
    'exit_code: 0\n\nstdout:\n{"login":"octocat"}',
    0,
  ),
  bashCall(
    "http-post",
    "curl -X POST https://api.example.com/v1/items -d 'name=lamp'",
    { method: "POST", host: API, target: `${API}/v1/items` },
    'exit_code: 0\n\nstdout:\n{"id":"item_1"}',
    0,
  ),
  bashCall(
    "http-put",
    "wget --method=PUT https://api.example.com/v1/items/1",
    { method: "PUT", host: API, target: `${API}/v1/items/1` },
    "exit_code: 0\n\nstdout:\nreplaced",
    0,
  ),
  bashCall(
    "http-patch",
    "http PATCH api.example.com/v1/items/1 price=12",
    { method: "PATCH", host: API, target: `${API}/v1/items/1` },
    "exit_code: 0\n\nstdout:\npatched",
    0,
  ),
  bashCall(
    "http-delete",
    "xh DELETE https://api.example.com/v1/items/1",
    { method: "DELETE", host: API, target: `${API}/v1/items/1` },
    "exit_code: 0\n\nstdout:\n",
    0,
  ),
  bashCall(
    "http-unknown-host",
    'curl "$API_URL/user?key=secret"',
    { method: "GET", host: null, target: "$API_URL/user" },
    "exit_code: 0\n\nstdout:\n{}",
    0,
  ),
  bashCall(
    "http-failed",
    "curl -X DELETE https://api.example.com/v1/items/9",
    { method: "DELETE", host: API, target: `${API}/v1/items/9` },
    "exit_code: 22\n\nstderr:\ncurl: (22) The requested URL returned error: 404",
    22,
    "curl: (22) The requested URL returned error: 404",
  ),
];

/** The bash tool's gallery: every program in the icon table, then the HTTP request rows. */
export function BashToolGallery(): JSX.Element {
  return (
    <div className="mb-10 space-y-8">
      <section>
        <h2 className="mb-3 text-sm font-medium text-zinc-300">
          Programs · {PROGRAMS.length}
        </h2>
        <div className="grid max-h-96 grid-cols-2 gap-x-6 gap-y-3 overflow-y-auto pr-2">
          {PROGRAMS.map((program) => (
            <div key={program} className="flex min-w-0 items-center gap-3">
              <BashProgramTile program={program} iconProgram={program} />
              <p className="font-mono text-xs text-zinc-300">{program}</p>
            </div>
          ))}
        </div>
      </section>
      <section>
        <h2 className="mb-3 text-sm font-medium text-zinc-300">
          HTTP requests
        </h2>
        <GalleryToolCalls calls={HTTP_CALLS} />
      </section>
    </div>
  );
}
