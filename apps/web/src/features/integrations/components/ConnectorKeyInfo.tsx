import { Link, Tooltip } from "@heroui/react";
import { SquareArrowUpRight02Icon, SquareLock02Icon } from "@icons";
import type { ConnectorCardInfo } from "@shared/api/generated";
import { toneVariants } from "@/components/shared/tone";

interface ConnectorKeyInfoProps {
  connector: ConnectorCardInfo;
}

/** One line: the host the key is sent to (the rest on hover), and where the user creates the key. */
export function ConnectorKeyInfo({ connector }: ConnectorKeyInfoProps) {
  const [firstHost, ...otherHosts] = connector.allowedHosts;
  return (
    <div className="flex items-center justify-between gap-3 text-xs text-zinc-500">
      <span className="flex min-w-0 items-center gap-1">
        <SquareLock02Icon className="size-3.5 shrink-0" />
        <span className="truncate">Only sent to {firstHost}</span>
        {otherHosts.length > 0 && (
          <Tooltip>
            <Tooltip.Trigger>
              <span className="shrink-0 cursor-default text-zinc-400">
                +{otherHosts.length} more
              </span>
            </Tooltip.Trigger>
            <Tooltip.Content>
              <div className="max-w-64 px-1 py-1.5 text-xs">
                {otherHosts.join(", ")}
              </div>
            </Tooltip.Content>
          </Tooltip>
        )}
      </span>
      {connector.tokenUrl && (
        <Link
          href={connector.tokenUrl}
          target="_blank"
          rel="noreferrer"
          className={toneVariants({
            tone: "muted",
            interactive: true,
            className: "shrink-0 gap-1 text-xs",
          })}
        >
          Get your API key
          <SquareArrowUpRight02Icon className="size-3" />
        </Link>
      )}
    </div>
  );
}
