import type { ToolCallsDataEntryData } from "@shared/api/generated";
import type { JSX } from "react";
import { BashProgramTile } from "@/features/chat/components/bubbles/bot/BashProgramTile";
import { describeBashCommand } from "@/features/chat/components/bubbles/bot/bashCommand";
import { BASH_PROGRAM_ICONS } from "@/features/chat/components/bubbles/bot/bashPrograms";
import { GalleryToolCalls } from "./GalleryToolCalls";

const PROGRAMS = Object.keys(BASH_PROGRAM_ICONS);

function bashCall(
  id: string,
  command: string,
  output: string,
  exitCode: number,
  failed = false,
): ToolCallsDataEntryData {
  return {
    tool_name: "bash",
    tool_category: "executor",
    message: "Running a command",
    integration_name: null,
    icon_url: null,
    inputs: { command },
    show_category: false,
    tool_call_id: id,
    output,
    exit_code: exitCode,
    failed,
  };
}

const HTTP_CALLS: ToolCallsDataEntryData[] = [
  bashCall(
    "http-get",
    "curl https://api.github.com/user?per_page=1",
    'exit_code: 0\n\nstdout:\n{"login":"octocat"}',
    0,
  ),
  bashCall(
    "http-post",
    "curl -X POST https://api.example.com/v1/items -d 'name=lamp'",
    'exit_code: 0\n\nstdout:\n{"id":"item_1"}',
    0,
  ),
  bashCall(
    "http-put",
    "wget --method=PUT https://api.example.com/v1/items/1",
    "exit_code: 0\n\nstdout:\nreplaced",
    0,
  ),
  bashCall(
    "http-patch",
    "http PATCH api.example.com/v1/items/1 price=12",
    "exit_code: 0\n\nstdout:\npatched",
    0,
  ),
  bashCall(
    "http-delete",
    "xh DELETE https://api.example.com/v1/items/1",
    "exit_code: 0\n\nstdout:\n",
    0,
  ),
  bashCall(
    "http-unknown-host",
    'curl "$API_URL/user?key=secret"',
    "exit_code: 0\n\nstdout:\n{}",
    0,
  ),
  bashCall(
    "http-failed",
    "curl -X DELETE https://api.example.com/v1/items/9",
    "exit_code: 22\n\nstderr:\ncurl: (22) The requested URL returned error: 404",
    22,
    true,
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
          {PROGRAMS.map((program) => {
            const description = describeBashCommand(`${program} --version`);
            return (
              <div key={program} className="flex min-w-0 items-center gap-3">
                <BashProgramTile description={description} />
                <div className="min-w-0">
                  <p className="font-mono text-xs text-zinc-300">{program}</p>
                  <p className="truncate text-[11px] text-zinc-500">
                    {description.ranTitle}
                  </p>
                </div>
              </div>
            );
          })}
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
