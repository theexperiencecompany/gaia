import { DISCORD_COMMUNITY_URL } from "@gaia/shared/constants/bots";
import { useQuery } from "@tanstack/react-query";
import { type Href, useRouter } from "expo-router";
import type { SFSymbol } from "expo-symbols";
import { Linking } from "react-native";
import { confirmSignOut } from "@/features/auth/confirm-sign-out";
import {
  planName,
  subscriptionStatusQuery,
} from "@/features/settings/settings-api";

const WHATSAPP_COMMUNITY_URL = "https://whatsapp.heygaia.io";
const RELEASE_NOTES_URL = "https://docs.heygaia.io/release-notes";

export interface ProfileMenuItem {
  label: string;
  symbol: SFSymbol;
  isDanger?: boolean;
  onPress: () => void;
}

interface ProfileMenuContent {
  /** The plan under the user's name, once known. */
  plan: string | undefined;
  openAccount: () => void;
  sections: { id: string; items: ProfileMenuItem[] }[];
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
            symbol: "brain",
            onPress: goTo("/settings/memories"),
          },
          {
            label: "Notifications",
            symbol: "bell",
            onPress: goTo("/settings/notifications"),
          },
          {
            label: "Connected apps",
            symbol: "powerplug",
            onPress: goTo("/settings/connected-apps"),
          },
        ],
      },
      {
        id: "community",
        items: [
          {
            label: "What's new",
            symbol: "shippingbox",
            onPress: visit(RELEASE_NOTES_URL),
          },
          {
            label: "Support",
            symbol: "questionmark.bubble",
            onPress: goTo("/settings/help"),
          },
          {
            label: "Join Discord",
            symbol: "bubble.left.and.bubble.right",
            onPress: visit(DISCORD_COMMUNITY_URL),
          },
          {
            label: "Join WhatsApp",
            symbol: "phone.bubble",
            onPress: visit(WHATSAPP_COMMUNITY_URL),
          },
        ],
      },
      {
        id: "account",
        items: [
          {
            label: "Settings",
            symbol: "gearshape",
            onPress: goTo("/settings"),
          },
          {
            label: "Sign out",
            symbol: "rectangle.portrait.and.arrow.right",
            isDanger: true,
            onPress: confirmSignOut,
          },
        ],
      },
    ],
  };
}
