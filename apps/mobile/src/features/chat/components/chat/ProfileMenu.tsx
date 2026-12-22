import { DISCORD_COMMUNITY_URL } from "@gaia/shared/constants/bots";
import { type Href, useRouter } from "expo-router";
import { Menu } from "heroui-native/menu";
import { Fragment } from "react";
import { Linking, StyleSheet, View } from "react-native";
import {
  ConnectIcon,
  CustomerSupportIcon,
  DiscordIcon,
  type GaiaIconComponent,
  Logout02Icon,
  Notification01Icon,
  Settings01Icon,
  WhatsappIcon,
} from "@/components/icons";
import { confirmSignOut } from "@/features/auth/confirm-sign-out";
import type { UserProfile } from "@/lib/session";
import { GlassSurface } from "@/ui/glass";
import { haptics } from "@/ui/haptics";
import { colors, fonts } from "@/ui/theme";
import { ProfilePicture } from "./ProfilePicture";

const WHATSAPP_COMMUNITY_URL = "https://whatsapp.heygaia.io";
const DANGER = "#f54180";

interface MenuEntry {
  label: string;
  icon: GaiaIconComponent;
  color?: string;
  onPress: () => void;
}

/** The user's picture, opening the same quick menu web keeps behind it. */
export function ProfileMenu({ user }: { user: UserProfile }) {
  const router = useRouter();
  const goTo = (href: Href) => () => router.push(href);
  const visit = (url: string) => () => void Linking.openURL(url);

  const sections: MenuEntry[][] = [
    [
      {
        label: "Notifications",
        icon: Notification01Icon,
        onPress: goTo("/settings/notifications"),
      },
      {
        label: "Connected apps",
        icon: ConnectIcon,
        onPress: goTo("/settings/connected-apps"),
      },
    ],
    [
      {
        label: "Join Discord",
        icon: DiscordIcon,
        color: "#5865F2",
        onPress: visit(DISCORD_COMMUNITY_URL),
      },
      {
        label: "Join WhatsApp",
        icon: WhatsappIcon,
        color: "#25d366",
        onPress: visit(WHATSAPP_COMMUNITY_URL),
      },
    ],
    [
      {
        label: "Support",
        icon: CustomerSupportIcon,
        onPress: goTo("/settings/help"),
      },
      { label: "Settings", icon: Settings01Icon, onPress: goTo("/settings") },
      {
        label: "Sign out",
        icon: Logout02Icon,
        color: DANGER,
        onPress: confirmSignOut,
      },
    ],
  ];

  return (
    <Menu>
      <Menu.Trigger
        testID="sidebar-profile"
        accessibilityLabel="Your menu"
        hitSlop={8}
        onPress={haptics.tap}
      >
        <ProfilePicture user={user} />
      </Menu.Trigger>
      <Menu.Portal>
        <Menu.Overlay style={StyleSheet.absoluteFill} />
        <Menu.Content
          presentation="popover"
          placement="top"
          align="start"
          offset={12}
          width={248}
          style={styles.content}
        >
          <GlassSurface style={StyleSheet.absoluteFill} />
          {sections.map((entries, index) => (
            <Fragment key={entries[0].label}>
              {index > 0 && <View style={styles.divider} />}
              {entries.map(({ label, icon: Icon, color, onPress }) => (
                <Menu.Item key={label} onPress={onPress} style={styles.item}>
                  <Icon size={20} color={color ?? colors.textSecondary} />
                  <Menu.ItemTitle
                    style={[styles.title, { color: color ?? colors.text }]}
                  >
                    {label}
                  </Menu.ItemTitle>
                </Menu.Item>
              ))}
            </Fragment>
          ))}
        </Menu.Content>
      </Menu.Portal>
    </Menu>
  );
}

const styles = StyleSheet.create({
  content: {
    borderRadius: 26,
    borderCurve: "continuous",
    overflow: "hidden",
    paddingVertical: 8,
    backgroundColor: "rgba(24,24,27,0.72)",
  },
  divider: {
    height: StyleSheet.hairlineWidth,
    marginVertical: 6,
    marginHorizontal: 16,
    backgroundColor: colors.hairlineStrong,
  },
  item: {
    flexDirection: "row",
    alignItems: "center",
    gap: 12,
    height: 44,
    paddingHorizontal: 16,
  },
  title: { fontFamily: fonts.medium, fontSize: 16 },
});
