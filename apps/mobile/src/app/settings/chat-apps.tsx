import {
  BOT_PLATFORM_ICONS,
  BOT_PLATFORM_LABELS,
} from "@gaia/shared/constants/channels";
import {
  BOT_PLATFORM_IDS,
  type BotPlatform,
} from "@gaia/shared/constants/platforms";
import {
  connectedAsLabel,
  connectStep,
  LINKED_PLATFORM_DETAILS,
  readPlatformLink,
} from "@gaia/shared/settings";
import * as WebBrowser from "expo-web-browser";
import { useEffect, useState } from "react";
import { Alert, AppState, Linking } from "react-native";
import { Text } from "@/components/card-kit/elements";
import { Spinner } from "@/components/card-kit/loading";
import { Picture } from "@/components/card-kit/media";
import { PhoneLinkSheet } from "@/features/settings/components/PhoneLinkSheet";
import { SettingsGroup } from "@/features/settings/components/SettingsGroup";
import { SettingsRow } from "@/features/settings/components/SettingsRow";
import { SettingsScreen } from "@/features/settings/components/SettingsScreen";
import {
  SettingsError,
  SettingsSkeleton,
} from "@/features/settings/components/SettingsStates";
import { usePlatformLinks } from "@/features/settings/hooks/usePlatformLinks";

export default function ChatAppsRoute() {
  const { links, isError, refetch, disconnect, connection } =
    usePlatformLinks();
  const [sheetPlatform, setSheetPlatform] = useState<BotPlatform | null>(null);

  // Linking finishes in another app, so read the links again on the way back.
  useEffect(() => {
    const subscription = AppState.addEventListener("change", (state) => {
      if (state === "active") void refetch();
    });
    return () => subscription.remove();
  }, [refetch]);

  const step = connection.data ? connectStep(connection.data) : null;
  const target = step?.kind === "text" ? step : null;

  const request = (platform: BotPlatform, phone?: string) =>
    connection.mutate(
      { platform, phone },
      {
        onSuccess: (response) => {
          const next = connectStep(response);
          if (next.kind === "oauth")
            void WebBrowser.openBrowserAsync(next.url).then(() => refetch());
          else if (next.kind === "text") setSheetPlatform(platform);
          else if (next.kind === "instructions") {
            const { actionLink } = next;
            Alert.alert(
              `Connect ${BOT_PLATFORM_LABELS[platform]}`,
              next.instructions,
              actionLink
                ? [
                    { text: "Cancel", style: "cancel" },
                    {
                      text: "Open",
                      onPress: () => void Linking.openURL(actionLink),
                    },
                  ]
                : undefined,
            );
          }
        },
      },
    );

  const connect = (platform: BotPlatform) => {
    connection.reset();
    if (LINKED_PLATFORM_DETAILS[platform].requiresPhone)
      setSheetPlatform(platform);
    else request(platform);
  };

  const confirmDisconnect = (platform: BotPlatform) =>
    Alert.alert(
      `Disconnect ${BOT_PLATFORM_LABELS[platform]}?`,
      "GAIA will stop reaching you there.",
      [
        { text: "Cancel", style: "cancel" },
        {
          text: "Disconnect",
          style: "destructive",
          onPress: () => disconnect(platform),
        },
      ],
    );

  const closeSheet = () => {
    connection.reset();
    setSheetPlatform(null);
    void refetch();
  };

  const renderPlatforms = () => {
    if (!links)
      return isError ? (
        <SettingsError onRetry={() => void refetch()} />
      ) : (
        <SettingsSkeleton rows={5} />
      );
    return (
      <SettingsGroup>
        {BOT_PLATFORM_IDS.map((platform) => {
          const { isLinked, linkedAs } = readPlatformLink(links, platform);
          const name = BOT_PLATFORM_LABELS[platform];
          const isConnecting =
            connection.isPending && connection.variables.platform === platform;
          return (
            <SettingsRow
              key={platform}
              label={name}
              detail={
                isLinked
                  ? connectedAsLabel(linkedAs)
                  : LINKED_PLATFORM_DETAILS[platform].description
              }
              icon={
                <Picture
                  src={BOT_PLATFORM_ICONS[platform]}
                  alt={name}
                  width={32}
                  height={32}
                  className="size-8"
                />
              }
              trailing={
                isConnecting ? (
                  <Spinner size="sm" />
                ) : (
                  <Text
                    className={
                      isLinked
                        ? "text-sm text-ink-muted"
                        : "text-sm text-accent"
                    }
                  >
                    {isLinked ? "Disconnect" : "Connect"}
                  </Text>
                )
              }
              isDisabled={connection.isPending && !isConnecting}
              onPress={() =>
                isLinked ? confirmDisconnect(platform) : connect(platform)
              }
              testID={`chat-app-${platform}`}
            />
          );
        })}
      </SettingsGroup>
    );
  };

  return (
    <SettingsScreen title="Chat apps">
      {renderPlatforms()}
      <PhoneLinkSheet
        platformName={BOT_PLATFORM_LABELS[sheetPlatform ?? "imessage"]}
        isOpen={sheetPlatform !== null}
        needsPhone={Boolean(
          sheetPlatform && LINKED_PLATFORM_DETAILS[sheetPlatform].requiresPhone,
        )}
        isSubmitting={connection.isPending}
        target={target}
        onSubmit={(phone) => {
          if (sheetPlatform) request(sheetPlatform, phone);
        }}
        onClose={closeSheet}
      />
    </SettingsScreen>
  );
}
