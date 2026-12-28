import { PackageOpenIcon } from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import type { PublicIntegrationResponse } from "@/features/integrations/types";
import { ToolDescription } from "./ToolDescription";
import { ToolList } from "./ToolList";
import { displayToolDescription, displayToolName } from "./toolCopy";

function EmptyTools() {
  return (
    <div className="flex flex-col items-center justify-center py-8 text-center">
      <PackageOpenIcon width={48} height={48} className="text-ink-ghost mb-4" />
      <p className="text-ink-faint max-w-md text-sm">
        What GAIA can do here is listed once someone connects it.
      </p>
    </div>
  );
}

/** Every tool, rendered on the server: the markdown parser never ships to the browser. */
export function IntegrationToolsCard({
  integration,
}: Readonly<{
  integration: PublicIntegrationResponse;
}>) {
  const connectedTools = integration.tools ?? [];
  // Until someone has connected the app, its page's own list says what it can do.
  const tools =
    connectedTools.length > 0
      ? connectedTools
      : (integration.content?.actions ?? []);
  // A written page already says what the app does; an empty box would only interrupt it.
  if (tools.length === 0 && integration.content?.intro) return null;
  const total = Math.max(integration.toolCount ?? 0, tools.length);

  return (
    <section
      className={surfaceVariants({
        tone: "panel",
        size: "lg",
        className: "rounded-4xl",
      })}
    >
      {tools.length > 0 ? (
        <>
          <h2 className="title-part mb-4">Available tools ({total})</h2>
          <ToolList
            items={tools.map((tool) => ({
              key: tool.name,
              label: displayToolName(tool.name, integration.name),
              description: tool.description ? (
                <ToolDescription
                  markdown={displayToolDescription(
                    tool.description,
                    integration.name,
                  )}
                />
              ) : null,
            }))}
          />
          {total > tools.length && (
            <p className="text-ink-faint mt-4 text-sm">
              And {total - tools.length} more once you connect it.
            </p>
          )}
        </>
      ) : (
        <EmptyTools />
      )}
    </section>
  );
}
