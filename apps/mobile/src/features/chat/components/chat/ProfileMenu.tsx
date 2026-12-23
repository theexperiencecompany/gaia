import { useProfileMenu } from "@/features/chat/hooks/useProfileMenu";
import type { UserProfile } from "@/lib/session";
import { PersonAvatar } from "@/ui/PersonAvatar";
import { SystemMenu } from "@/ui/SystemMenu";

/** The user's picture, opening web's shortcuts, community links, settings and sign out. */
export function ProfileMenu({ user }: { user: UserProfile }) {
  const { plan, openAccount, sections } = useProfileMenu();
  return (
    <SystemMenu
      accessibilityLabel="Your menu"
      trigger={<PersonAvatar user={user} />}
      header={{
        title: user.name,
        subtitle: plan ?? user.email,
        onPress: openAccount,
      }}
      sections={sections}
    />
  );
}
