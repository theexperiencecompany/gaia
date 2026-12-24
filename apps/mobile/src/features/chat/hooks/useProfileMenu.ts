import { DISCORD_COMMUNITY_URL } from "@gaia/shared/constants/bots";
import { type Href, useRouter } from "expo-router";
import { Linking } from "react-native";
import { confirmSignOut } from "@/features/auth/confirm-sign-out";
import { usePlan } from "@/features/billing/usePlan";
import { TEST_ORIGIN } from "@/lib/test-server";
import type { SystemMenuProps } from "@/ui/SystemMenu.types";

const WHATSAPP_COMMUNITY_URL = "https://whatsapp.heygaia.io";
const RELEASE_NOTES_URL = "https://docs.heygaia.io/release-notes";

interface ProfileMenuContent {
  /** The plan under the user's name, once known. */
  plan: string | undefined;
  openAccount: () => void;
  sections: SystemMenuProps["sections"];
}

/** What the user's picture opens: web's shortcuts, community links, settings and sign out. */
export function useProfileMenu(): ProfileMenuContent {
  const router = useRouter();
  const { plan } = usePlan();
  const goTo = (href: Href) => () => router.push(href);
  const visit = (url: string) => () => void Linking.openURL(url);

  return {
    plan: plan?.summary,
    openAccount: goTo("/settings/account"),
    sections: [
      {
        id: "shortcuts",
        items: [
          {
            label: "Memories",
            icon: "Brain02Icon",
            onPress: goTo("/settings/memories"),
          },
          {
            label: "Usage",
            icon: "ChartRingIcon",
            onPress: goTo("/settings/usage"),
          },
          {
            label: "Notifications",
            icon: "NotificationIcon",
            onPress: goTo("/settings/notifications"),
          },
          {
            label: "Connected apps",
            icon: "ConnectIcon",
            onPress: goTo("/settings/connected-apps"),
          },
          {
            label: "What's new",
            icon: "PackageOpenIcon",
            onPress: visit(RELEASE_NOTES_URL),
          },
        ],
      },
      {
        id: "community",
        isRow: true,
        items: [
          {
            label: "Support",
            icon: "CustomerService01Icon",
            onPress: goTo("/settings/help"),
          },
          {
            label: "Discord",
            icon: "DiscordIcon",
            onPress: visit(DISCORD_COMMUNITY_URL),
          },
          {
            label: "WhatsApp",
            icon: "WhatsappIcon",
            onPress: visit(WHATSAPP_COMMUNITY_URL),
          },
        ],
      },
      {
        id: "account",
        items: [
          ...(TEST_ORIGIN
            ? [
                {
                  label: "Test people",
                  icon: "UserMultipleIcon" as const,
                  onPress: goTo("/dev/people"),
                },
              ]
            : []),
          {
            label: "Settings",
            icon: "Settings01Icon",
            onPress: goTo("/settings"),
          },
          {
            label: "Sign out",
            icon: "Logout02Icon",
            isDanger: true,
            onPress: confirmSignOut,
          },
        ],
      },
    ],
  };
}
