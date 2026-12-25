"use client";

import { Spinner } from "@heroui/react";
import { ConnectIcon, RedoIcon, RemoveCircleIcon } from "@icons";
import {
  CONNECT_ACTION_LABEL,
  type IntegrationConnectionState,
} from "@shared/utils";
import { GaiaButton } from "@/components/shared/GaiaButton";

import { RaisedButton } from "@/components/ui/raised-button";

/** The primary connect action; its state picks Connect, Retry or Reconnect. */
interface ConnectAction {
  state: IntegrationConnectionState;
  isPending: boolean;
  onConnect: () => void;
}

/**
 * The remove action; presence decides whether the actions collapse into a
 * single connect button or a connect button beside a quiet remove button.
 */
interface RemoveAction {
  /** "delete" removes a custom integration; "disconnect" revokes access. */
  kind: "delete" | "disconnect";
  deleteText: string;
  labelText: string;
  isDeletePending: boolean;
  isDisconnectPending: boolean;
  onDelete: () => void;
  onDisconnect: () => void;
}

interface NotConnectedActionsProps {
  connect: ConnectAction;
  remove?: RemoveAction | null;
}

function ConnectActionIcon({ state }: { state: IntegrationConnectionState }) {
  return state === "disconnected" ? (
    <ConnectIcon width={18} height={18} />
  ) : (
    <RedoIcon width={18} height={18} />
  );
}

/**
 * Actions for a not-yet-connected integration: Connect, Retry or Reconnect,
 * beside a remove action when one is given, otherwise a single button.
 */
export function NotConnectedActions({
  connect,
  remove = null,
}: Readonly<NotConnectedActionsProps>) {
  const label = CONNECT_ACTION_LABEL[connect.state];

  if (!remove) {
    return (
      <RaisedButton
        tone={connect.state === "pending" ? "warning" : "accent"}
        className="font-medium"
        onClick={connect.onConnect}
        disabled={connect.isPending}
      >
        {connect.isPending ? (
          <>
            <Spinner size="sm" color="current" />
            Connecting...
          </>
        ) : (
          <>
            <ConnectActionIcon state={connect.state} />
            {label}
          </>
        )}
      </RaisedButton>
    );
  }

  const removePending =
    remove.kind === "delete"
      ? remove.isDeletePending
      : remove.isDisconnectPending;
  return (
    <div className="flex w-full gap-2">
      <GaiaButton
        className="flex-1"
        onPress={connect.onConnect}
        isPending={connect.isPending}
        isDisabled={connect.isPending}
        variant="warning-soft"
      >
        {!connect.isPending && <ConnectActionIcon state={connect.state} />}
        {label}
      </GaiaButton>
      <GaiaButton
        onPress={
          remove.kind === "delete" ? remove.onDelete : remove.onDisconnect
        }
        isPending={removePending}
        isDisabled={removePending}
        variant="ghost"
        tone="muted"
      >
        <RemoveCircleIcon width={18} height={18} className="outline-0!" />
        {remove.kind === "delete" ? remove.deleteText : remove.labelText}
      </GaiaButton>
    </div>
  );
}
