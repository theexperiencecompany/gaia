import { SquareLock01Icon } from "@icons";
import { formatToolName } from "@shared/utils";
import type React from "react";
import { Press } from "@/components/card-kit/press";
import type { ToolInfo } from "@/features/chat/api/toolsApi";
import { IntegrationIcon } from "@/features/integrations/components/IntegrationIcon";

interface LockedToolItemProps {
  tool: Pick<ToolInfo, "name" | "category" | "display_name" | "icon_url">;
  onConnect?: () => void;
}

export const LockedToolItem: React.FC<LockedToolItemProps> = ({
  tool,
  onConnect,
}) => {
  return (
    <Press
      aria-label={`Connect ${tool.display_name} to use ${formatToolName(tool.name)}`}
      className="group relative mx-2 mb-1 block w-[calc(100%_-_1rem)] cursor-pointer text-left"
      onPress={onConnect}
    >
      {/* Overlay */}
      <div className="absolute inset-0 z-10" />

      {/* Tool content */}
      <div className="relative rounded-xl border border-transparent p-2">
        <div className="flex items-center gap-2">
          {/* Icon */}
          <div className="flex-shrink-0 blur-xs brightness-50 transition group-hover:blur-none group-hover:brightness-100">
            <IntegrationIcon
              integrationId={tool.category}
              iconUrl={tool.icon_url}
              size={20}
              showBackground
            />
          </div>

          {/* Content */}
          <div className="min-w-0 flex-1">
            <div className="flex items-center justify-between gap-2">
              <span className="truncate text-sm text-ink-body blur-xs brightness-50 transition group-hover:blur-none group-hover:brightness-100">
                {formatToolName(tool.name)}
              </span>

              <div className="flex w-fit items-center gap-2">
                <SquareLock01Icon
                  width={15}
                  height={15}
                  className="text-ink-faint"
                />
                <span className="rounded-full bg-card px-2 py-0.5 text-xs text-ink-muted outline-1 outline-line-strong">
                  {tool.display_name}
                </span>
              </div>
            </div>
          </div>
        </div>
      </div>
    </Press>
  );
};
