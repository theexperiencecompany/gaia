import { Link } from "@heroui/react";
import { SquareArrowUpRight02Icon, SquareLock02Icon } from "@icons";
import type { ConnectorCardInfo, KeyMethodCard } from "@shared/api/generated";
import { TruncatedText } from "@/components/shared/TruncatedText";
import { toneVariants } from "@/components/shared/tone";
import { keyLinkLabel } from "@/features/integrations/utils/connectMethods";

const MAX_INLINE_HOSTS = 2;

interface ConnectorKeyInfoProps {
  connector: ConnectorCardInfo;
  /** The key method on show, whose page the link opens; null when the user signs in instead. */
  keyMethod: KeyMethodCard | null;
  /** What the user has typed into the key method's fields so far, by field name. */
  entered?: Record<string, string>;
}

/** The user's own host as the card names it: what they typed, else the field that takes it. */
function ownHost(
  keyMethod: KeyMethodCard | null,
  entered: Record<string, string> | undefined,
): string | null {
  const field = keyMethod?.fields.find((f) => f.name === keyMethod.hostField);
  if (!field) return null;
  return entered?.[field.name]?.trim() || `your ${field.label}`;
}

/**
 * Where the user creates the key, and the hosts the credential is sent to (all of them on
 * hover): the connector's own, and first the user's own host when the key takes one. What
 * GAIA runs lives in the terminal view, not here.
 */
export function ConnectorKeyInfo({
  connector,
  keyMethod,
  entered,
}: ConnectorKeyInfoProps) {
  const userHost = ownHost(keyMethod, entered);
  const hosts = userHost
    ? [userHost, ...connector.allowedHosts]
    : connector.allowedHosts;
  const shownHosts = hosts.slice(0, MAX_INLINE_HOSTS);
  const hiddenHostCount = hosts.length - shownHosts.length;
  const hostsLabel =
    hiddenHostCount > 0
      ? `Only sent to ${shownHosts.join(", ")} +${hiddenHostCount} more`
      : `Only sent to ${shownHosts.join(" and ")}`;
  return (
    <div className="flex flex-col gap-1.5 text-xs text-zinc-500">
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
      <span className="flex min-w-0 items-center gap-1">
        <SquareLock02Icon className="size-3.5 shrink-0" />
        <TruncatedText fullText={`Only sent to ${hosts.join(", ")}`}>
          {hostsLabel}
        </TruncatedText>
      </span>
    </div>
  );
}
