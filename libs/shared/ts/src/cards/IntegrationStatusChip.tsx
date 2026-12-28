import { Chip } from "@card-kit";
import {
  CONNECTION_STATE_LABEL,
  type IntegrationConnectionState,
} from "../utils/integrationStatus";

const STATE_COLOR = {
  connected: "success",
  pending: "default",
  expired: "danger",
  disconnected: "default",
} as const satisfies Record<IntegrationConnectionState, string>;

interface IntegrationStatusChipProps {
  state: IntegrationConnectionState;
  /** A connect that just failed in place, before the list knows. */
  failed?: boolean;
  /** A sign-in under way: the chip says so rather than "Not Connected". */
  connecting?: boolean;
  className?: string;
}

/** One integration's connection state as a chip: quiet when nothing is wrong. */
export function IntegrationStatusChip({
  state,
  failed = false,
  connecting = false,
  className,
}: Readonly<IntegrationStatusChipProps>) {
  let label = CONNECTION_STATE_LABEL[state];
  if (connecting) label = "Connecting…";
  if (failed) label = "Failed";
  return (
    <Chip
      size="sm"
      variant="soft"
      color={failed ? "danger" : STATE_COLOR[state]}
      className={className}
    >
      {label}
    </Chip>
  );
}
