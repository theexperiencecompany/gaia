import { Link, Tooltip } from "@heroui/react";
import {
  ComputerTerminal01Icon,
  SquareArrowUpRight02Icon,
  SquareLock02Icon,
} from "@icons";
import type { ConnectorCardInfo, KeyMethodCard } from "@shared/api/generated";
import { toneVariants } from "@/components/shared/tone";
import { keyLinkLabel } from "@/features/integrations/utils/connectMethods";

interface ConnectorKeyInfoProps {
  connector: ConnectorCardInfo;
  /** The key method on show, whose page the link opens; null when the user signs in instead. */
  keyMethod: KeyMethodCard | null;
}

/**
 * The host the credential is sent to (the rest on hover) and where the user creates the key;
 * for a spec GAIA did not ship, also the command it runs with and what it installs.
 */
export function ConnectorKeyInfo({
  connector,
  keyMethod,
}: ConnectorKeyInfoProps) {
  const [firstHost, ...otherHosts] = connector.allowedHosts;
  return (
    <div className="flex flex-col gap-1.5 text-xs text-zinc-500">
      <div className="flex items-center justify-between gap-3">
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
        {keyMethod?.tokenUrl && (
          <Link
            href={keyMethod.tokenUrl}
            target="_blank"
            rel="noreferrer"
            className={toneVariants({
              tone: "muted",
              interactive: true,
              className: "shrink-0 gap-1 text-xs",
            })}
          >
            {keyLinkLabel(keyMethod)}
            <SquareArrowUpRight02Icon className="size-3" />
          </Link>
        )}
      </div>
      {connector.command && (
        <RunsCommand
          command={connector.command}
          installs={connector.installs}
        />
      )}
    </div>
  );
}

interface RunsCommandProps {
  command: string;
  installs?: string[];
}

/** The command GAIA runs for the user, and what it installs first. */
export function RunsCommand({ command, installs }: RunsCommandProps) {
  return (
    <span className="flex min-w-0 items-start gap-1 text-xs text-zinc-500">
      <ComputerTerminal01Icon className="mt-px size-3.5 shrink-0" />
      <span className="min-w-0 break-words">
        Runs <span className="font-mono">{command}</span>
        {installs && installs.length > 0 && (
          <> after installing {installs.join(", ")}</>
        )}
      </span>
    </span>
  );
}
