import { useProfileMenu } from "@/features/chat/hooks/useProfileMenu";
import type { UserProfile } from "@/lib/session";
import { SystemMenu } from "@/ui/SystemMenu";
import { ProfilePicture } from "./ProfilePicture";

/** The user's picture, opening web's shortcuts, community links, settings and sign out. */
export function ProfileMenu({ user }: { user: UserProfile }) {
  const { plan, openAccount, sections } = useProfileMenu();
  return (
    <SystemMenu
      accessibilityLabel="Your menu"
      trigger={<ProfilePicture user={user} />}
      header={{
        title: user.name,
        subtitle: plan ?? user.email,
        onPress: openAccount,
      }}
      sections={sections}
    />
  );
}
