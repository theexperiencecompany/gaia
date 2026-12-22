import { Pressable } from "react-native";
import { showActions } from "@/components/card-kit/show-actions";
import { useProfileMenu } from "@/features/chat/hooks/useProfileMenu";
import type { UserProfile } from "@/lib/session";
import { ProfilePicture } from "./ProfilePicture";

/** The user's picture, opening its menu as an action list; iOS has the system's glass one. */
export function ProfileMenu({ user }: { user: UserProfile }) {
  const { sections } = useProfileMenu();
  return (
    <Pressable
      testID="sidebar-profile"
      accessibilityRole="button"
      accessibilityLabel="Your menu"
      hitSlop={8}
      onPress={() =>
        showActions(
          sections.flatMap(({ items }) =>
            items.map(({ label, isDanger, onPress }) => ({
              id: label,
              label,
              isDestructive: isDanger,
              onPress,
            })),
          ),
          () => undefined,
        )
      }
    >
      <ProfilePicture user={user} />
    </Pressable>
  );
}
