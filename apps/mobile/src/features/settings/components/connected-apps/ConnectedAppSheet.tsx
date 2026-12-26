import type { ConnectedAppResponse } from "@gaia/shared/api/generated";
import { ACCESS_LABELS } from "@gaia/shared/settings";
import { formatDate, formatRelativeTime } from "@gaia/shared/utils";
import { Text } from "@/components/card-kit/elements";
import { Sheet } from "@/components/card-kit/sheet";
import { SettingsGroup } from "../SettingsGroup";
import { SettingsRow } from "../SettingsRow";

interface ConnectedAppSheetProps {
  /** The app it is about, kept while the sheet slides away. */
  connected: ConnectedAppResponse | undefined;
  isOpen: boolean;
  onMakeReadOnly: (connected: ConnectedAppResponse) => void;
  onDisconnect: (connected: ConnectedAppResponse) => void;
  onClose: () => void;
}

/** What one app may do with their GAIA, and the ways to take that back. */
export function ConnectedAppSheet({
  connected,
  isOpen,
  onMakeReadOnly,
  onDisconnect,
  onClose,
}: ConnectedAppSheetProps) {
  const facts = connected
    ? [
        { label: "Access", value: ACCESS_LABELS[connected.access] },
        {
          label: "Connected",
          value: formatDate(connected.connected_at, "medium"),
        },
        ...(connected.last_used_at
          ? [
              {
                label: "Last active",
                value: formatRelativeTime(connected.last_used_at),
              },
            ]
          : []),
      ]
    : [];
  return (
    <Sheet title={connected?.app.name ?? ""} isOpen={isOpen} onClose={onClose}>
      <SettingsGroup>
        {facts.map(({ label, value }) => (
          <SettingsRow
            key={label}
            label={label}
            trailing={<Text className="text-ink-muted">{value}</Text>}
          />
        ))}
        {connected ? (
          <SettingsRow
            label="From"
            detail={connected.app.verified ? "Verified" : "Not verified"}
            trailing={
              <Text className="text-ink-muted">
                {connected.app.identity_host}
              </Text>
            }
          />
        ) : null}
      </SettingsGroup>
      {connected ? (
        <SettingsGroup footer="Disconnecting cuts its access right away.">
          {connected.access === "read_write" ? (
            <SettingsRow
              label="Make read only"
              onPress={() => onMakeReadOnly(connected)}
            />
          ) : null}
          <SettingsRow
            label="Disconnect"
            isDanger
            onPress={() => onDisconnect(connected)}
          />
        </SettingsGroup>
      ) : null}
    </Sheet>
  );
}
