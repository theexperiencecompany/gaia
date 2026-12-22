import { DISCORD_COMMUNITY_URL } from "@gaia/shared/constants/bots";
import { useQuery } from "@tanstack/react-query";
import { type Href, useRouter } from "expo-router";
import { Linking } from "react-native";
import { confirmSignOut } from "@/features/auth/confirm-sign-out";
import {
  planName,
  subscriptionStatusQuery,
} from "@/features/settings/settings-api";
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
  const { data: subscription } = useQuery(subscriptionStatusQuery);
  const goTo = (href: Href) => () => router.push(href);
  const visit = (url: string) => () => void Linking.openURL(url);

  return {
    plan: subscription && planName(subscription),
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
