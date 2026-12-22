import {
  Button,
  Host,
  HStack,
  Image,
  List,
  Section,
  Spacer,
  Stepper,
  Text,
  Toggle,
  VStack,
} from "@expo/ui/swift-ui";
import {
  accessibilityIdentifier,
  accessibilityLabel,
  background,
  buttonStyle,
  controlSize,
  font,
  foregroundStyle,
  frame,
  lineLimit,
  listStyle,
  padding,
  shapes,
  tint,
  truncationMode,
} from "@expo/ui/swift-ui/modifiers";
import type {
  ChannelPreferences,
  QuietHours,
} from "@gaia/shared/api/generated";
import { Redirect, useRouter } from "expo-router";
import { useEffect, useState } from "react";
import { StyleSheet, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { signOut } from "@/features/auth/auth-store";
import {
  CHANNEL_LABELS,
  type ChannelWithSwitch,
  disconnectPlatform,
  fetchChannelPreferences,
  fetchPlatformLinks,
  fetchQuietHours,
  NOTIFICATION_CHANNELS,
  PLATFORM_KEYS,
  PLATFORM_LABELS,
  type PlatformLinks,
  updateChannelPreference,
  updateQuietHours,
} from "@/features/settings/settings-api";
import { useSessionStore } from "@/lib/session";
import { colors } from "@/ui/theme";

const SECTION_HEADER = [
  font({ size: 12, weight: "semibold" }),
  foregroundStyle("#8491a8"),
];

function initialOf(name: string): string {
  return (name.trim()[0] ?? "G").toUpperCase();
}

/** 22 → "10 PM", 8 → "8 AM": the hour a quiet-hours stepper is set to. */
function clockHour(hour: number): string {
  const h = ((hour % 24) + 24) % 24;
  const suffix = h < 12 ? "AM" : "PM";
  const display = h % 12 === 0 ? 12 : h % 12;
  return `${display} ${suffix}`;
}

/** Native iOS Settings: Account, Linked accounts and notification channels, wired to the API. */
export default function SettingsScreen() {
  const router = useRouter();
  const insets = useSafeAreaInsets();
  const session = useSessionStore((state) => state.session);
  const [preferences, setPreferences] = useState<ChannelPreferences | null>(
    null,
  );
  const [links, setLinks] = useState<PlatformLinks | null>(null);
  const [quietHours, setQuietHours] = useState<QuietHours | null>(null);

  useEffect(() => {
    void fetchChannelPreferences()
      .then(setPreferences)
      .catch(() => undefined);
    void fetchPlatformLinks()
      .then(setLinks)
      .catch(() => setLinks({}));
    void fetchQuietHours()
      .then(setQuietHours)
      .catch(() => undefined);
  }, []);

  if (!session) return <Redirect href="/login" />;
  const user = session.user;

  const toggleChannel = (channel: ChannelWithSwitch, enabled: boolean) => {
    setPreferences((current) =>
      current ? { ...current, [channel]: enabled } : current,
    );
    void updateChannelPreference(channel, enabled).catch(() => {
      void fetchChannelPreferences()
        .then(setPreferences)
        .catch(() => undefined);
    });
  };

  const saveQuietHours = (next: QuietHours) => {
    setQuietHours(next);
    void updateQuietHours(next).catch(() => {
      void fetchQuietHours()
        .then(setQuietHours)
        .catch(() => undefined);
    });
  };

  const disconnect = (platform: string) => {
    void disconnectPlatform(platform)
      .then(() =>
        setLinks((current) => {
          if (!current) return current;
          const next = { ...current };
          delete next[platform];
          return next;
        }),
      )
      .catch(() => undefined);
  };

  const handleSignOut = () => {
    void signOut().then(() => router.replace("/login"));
  };

  return (
    <View style={styles.root} testID="settings-screen">
      <Host style={styles.host} colorScheme="dark" seedColor={colors.accent}>
        <VStack
          spacing={0}
          modifiers={[
            frame({
              maxWidth: 10000,
              maxHeight: 10000,
              alignment: "topLeading",
            }),
          ]}
        >
          <HStack
            spacing={10}
            modifiers={[
              padding({ top: insets.top + 6, leading: 10, trailing: 16 }),
            ]}
          >
            <Button
              onPress={() => router.back()}
              modifiers={[
                buttonStyle("glass"),
                controlSize("regular"),
                accessibilityLabel("Back"),
                accessibilityIdentifier("settings-back"),
              ]}
            >
              <Image systemName="chevron.left" size={15} color={colors.text} />
            </Button>
            <Text
              modifiers={[
                font({ size: 28, weight: "bold" }),
                foregroundStyle(colors.text),
                padding({ leading: 6 }),
              ]}
            >
              Settings
            </Text>
            <Spacer />
          </HStack>

          <List
            modifiers={[
              listStyle("insetGrouped"),
              frame({ maxWidth: 10000, maxHeight: 10000 }),
            ]}
          >
            <Section header={<Text modifiers={SECTION_HEADER}>Account</Text>}>
              <HStack spacing={12} modifiers={[padding({ vertical: 4 })]}>
                <Text
                  modifiers={[
                    font({ size: 15, weight: "semibold" }),
                    foregroundStyle("#e6f4ff"),
                    frame({ width: 40, height: 40 }),
                    background("#17324a", shapes.circle()),
                  ]}
                >
                  {initialOf(user.name)}
                </Text>
                <VStack spacing={2} alignment="leading">
                  <Text
                    modifiers={[
                      font({ size: 16, weight: "semibold" }),
                      foregroundStyle(colors.text),
                      lineLimit(1),
                    ]}
                  >
                    {user.name}
                  </Text>
                  <Text
                    modifiers={[
                      font({ size: 12, weight: "regular" }),
                      foregroundStyle("#7f8ba1"),
                      lineLimit(1),
                      truncationMode("middle"),
                    ]}
                  >
                    {user.email}
                  </Text>
                </VStack>
              </HStack>
              <Button
                onPress={handleSignOut}
                modifiers={[
                  buttonStyle("plain"),
                  accessibilityIdentifier("settings-sign-out"),
                ]}
              >
                <HStack
                  spacing={10}
                  modifiers={[frame({ maxWidth: 10000, alignment: "leading" })]}
                >
                  <Image
                    systemName="rectangle.portrait.and.arrow.right"
                    size={15}
                    color="#ff453a"
                  />
                  <Text
                    modifiers={[
                      font({ size: 15, weight: "regular" }),
                      foregroundStyle("#ff453a"),
                    ]}
                  >
                    Sign out
                  </Text>
                </HStack>
              </Button>
            </Section>

            <Section
              header={<Text modifiers={SECTION_HEADER}>Linked accounts</Text>}
            >
              {PLATFORM_KEYS.map((platform) => {
                const linked = Boolean(links?.[platform]);
                return (
                  <HStack key={platform} spacing={10}>
                    <Text
                      modifiers={[
                        font({ size: 15, weight: "regular" }),
                        foregroundStyle(colors.text),
                      ]}
                    >
                      {PLATFORM_LABELS[platform]}
                    </Text>
                    <Spacer />
                    {linked ? (
                      // biome-ignore lint/a11y/useValidAriaRole: expo/ui SwiftUI ButtonRole, not an ARIA role
                      <Button
                        label="Disconnect"
                        role="destructive"
                        onPress={() => disconnect(platform)}
                        modifiers={[
                          buttonStyle("borderless"),
                          controlSize("small"),
                          accessibilityIdentifier(`disconnect-${platform}`),
                        ]}
                      />
                    ) : (
                      <Text
                        modifiers={[
                          font({ size: 12, weight: "regular" }),
                          foregroundStyle("#6f7b91"),
                        ]}
                      >
                        Not linked
                      </Text>
                    )}
                  </HStack>
                );
              })}
            </Section>

            <Section
              header={<Text modifiers={SECTION_HEADER}>Notifications</Text>}
            >
              {NOTIFICATION_CHANNELS.map((channel) => (
                <Toggle
                  key={channel}
                  label={CHANNEL_LABELS[channel]}
                  isOn={preferences?.[channel] ?? true}
                  onIsOnChange={(enabled) => toggleChannel(channel, enabled)}
                  modifiers={[
                    tint(colors.accent),
                    accessibilityIdentifier(`toggle-${channel}`),
                  ]}
                />
              ))}
            </Section>

            {quietHours ? (
              <Section
                header={<Text modifiers={SECTION_HEADER}>Quiet hours</Text>}
              >
                <Toggle
                  label="Pause notifications"
                  isOn={quietHours.enabled}
                  onIsOnChange={(enabled) =>
                    saveQuietHours({ ...quietHours, enabled })
                  }
                  modifiers={[
                    tint(colors.accent),
                    accessibilityIdentifier("toggle-quiet-hours"),
                  ]}
                />
                {quietHours.enabled ? (
                  <>
                    <Stepper
                      label={`From ${clockHour(quietHours.start_hour)}`}
                      value={quietHours.start_hour}
                      min={0}
                      max={23}
                      step={1}
                      onValueChange={(start_hour) =>
                        saveQuietHours({ ...quietHours, start_hour })
                      }
                      modifiers={[accessibilityIdentifier("quiet-start")]}
                    />
                    <Stepper
                      label={`Until ${clockHour(quietHours.end_hour)}`}
                      value={quietHours.end_hour}
                      min={0}
                      max={23}
                      step={1}
                      onValueChange={(end_hour) =>
                        saveQuietHours({ ...quietHours, end_hour })
                      }
                      modifiers={[accessibilityIdentifier("quiet-end")]}
                    />
                  </>
                ) : null}
              </Section>
            ) : null}
          </List>
        </VStack>
      </Host>
    </View>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: colors.bg },
  host: { flex: 1 },
});
