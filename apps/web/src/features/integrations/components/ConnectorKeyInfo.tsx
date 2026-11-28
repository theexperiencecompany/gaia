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
 * The hosts the credential is sent to (all of them on hover) and where the user creates the key;
 * for a spec GAIA did not ship, also the command it runs with and what it installs.
 */
export function ConnectorKeyInfo({
  connector,
  keyMethod,
}: ConnectorKeyInfoProps) {
  const [firstHost, ...otherHosts] = connector.allowedHosts;
  const hostsLabel =
    otherHosts.length > 0
      ? `Only sent to ${firstHost} and ${otherHosts.length} more`
      : `Only sent to ${firstHost}`;
  return (
    <div className="flex flex-col gap-1.5 text-xs text-zinc-500">
      <Tooltip>
        <Tooltip.Trigger>
          <span className="flex min-w-0 cursor-default items-center gap-1">
            <SquareLock02Icon className="size-3.5 shrink-0" />
            <span className="truncate">{hostsLabel}</span>
          </span>
        </Tooltip.Trigger>
        <Tooltip.Content>
          <div className="max-w-72 px-1 py-1.5 text-xs break-words">
            Only sent to {connector.allowedHosts.join(", ")}
          </div>
        </Tooltip.Content>
      </Tooltip>
      {keyMethod?.tokenUrl && (
        <Link
          href={keyMethod.tokenUrl}
          target="_blank"
          rel="noreferrer"
          className={toneVariants({
            tone: "muted",
            interactive: true,
            className: "w-fit gap-1 text-xs",
          })}
        >
          {keyLinkLabel(keyMethod)}
          <SquareArrowUpRight02Icon className="size-3" />
        </Link>
      )}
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
