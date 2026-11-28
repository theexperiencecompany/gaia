import { Chip } from "@heroui/react";
import {
  CONNECTION_STATE_LABEL,
  type IntegrationConnectionState,
} from "@shared/utils";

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
  className?: string;
}

/** One integration's connection state as a chip: quiet when nothing is wrong. */
export function IntegrationStatusChip({
  state,
  failed = false,
  className,
}: IntegrationStatusChipProps) {
  return (
    <Chip
      size="sm"
      variant="soft"
      color={failed ? "danger" : STATE_COLOR[state]}
      className={className}
    >
      {failed ? "Failed" : CONNECTION_STATE_LABEL[state]}
    </Chip>
  );
}
