import { Link01Icon, Settings01Icon, Unlink01Icon } from "@icons";
import type { MenuAction } from "@shared/cards/menu";
import type { ShareLink } from "@/features/short-links/hooks/useShareLink";

/**
 * The share entries of a menu; "Stop sharing" only while a live link exists.
 * Whoever renders the menu also renders ShareLinkSettingsModal for the hook.
 */
export function shareLinkActions(share: ShareLink): MenuAction[] {
  const actions: MenuAction[] = [
    {
      id: "copy-link",
      label: "Copy link",
      icon: Link01Icon,
      onPress: share.copyLink,
    },
    {
      id: "share-settings",
      label: "Share settings",
      icon: Settings01Icon,
      onPress: share.openSettings,
    },
  ];
  if (share.isShared)
    actions.push({
      id: "stop-sharing",
      label: "Stop sharing",
      icon: Unlink01Icon,
      isDestructive: true,
      onPress: share.stopSharing,
    });
  return actions;
}
