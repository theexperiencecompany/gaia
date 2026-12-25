import { useQuery } from "@tanstack/react-query";
import { CopyButton } from "@/components/card-kit/copy-button";
import { mcpAddressQuery } from "../../settings-api";
import { SettingsGroup } from "../SettingsGroup";
import { SettingsRow } from "../SettingsRow";

/** The address to give another app, where the server takes apps at all. */
export function ServerAddress() {
  const { data: address, isError, refetch } = useQuery(mcpAddressQuery());
  if (isError && address === undefined)
    return (
      <SettingsGroup>
        <SettingsRow
          label="Couldn't load your server address"
          detail="Tap to try again."
          onPress={() => void refetch()}
        />
      </SettingsGroup>
    );
  if (!address) return null;
  return (
    <SettingsGroup footer="In Claude, ChatGPT or Cursor, add a connector with this address, then approve it on the page that opens.">
      <SettingsRow
        label="Server address"
        detail={address}
        trailing={<CopyButton textToCopy={address} />}
      />
    </SettingsGroup>
  );
}
