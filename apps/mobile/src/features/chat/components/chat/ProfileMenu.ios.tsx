import {
  Button,
  Host,
  Menu,
  RNHostView,
  Section,
  Text,
} from "@expo/ui/swift-ui";
import { accessibilityLabel, menuOrder } from "@expo/ui/swift-ui/modifiers";
import { useProfileMenu } from "@/features/chat/hooks/useProfileMenu";
import type { UserProfile } from "@/lib/session";
import { ProfilePicture } from "./ProfilePicture";

/** The user's picture, opening the system's own glass menu. */
export function ProfileMenu({ user }: { user: UserProfile }) {
  const { plan, openAccount, sections } = useProfileMenu();
  return (
    <Host matchContents colorScheme="dark">
      <Menu
        // Opening upwards, iOS would otherwise put Sign out first.
        modifiers={[menuOrder("fixed"), accessibilityLabel("Your menu")]}
        label={
          <RNHostView matchContents>
            <ProfilePicture user={user} />
          </RNHostView>
        }
      >
        <Section>
          <Button onPress={openAccount}>
            <Text>{user.name}</Text>
            <Text>{plan ?? user.email}</Text>
          </Button>
        </Section>
        {sections.map(({ id, items }) => (
          <Section key={id}>
            {items.map(({ label, symbol, isDanger, onPress }) => (
              <Button
                key={label}
                label={label}
                systemImage={symbol}
                role={isDanger ? "destructive" : "default"}
                onPress={onPress}
              />
            ))}
          </Section>
        ))}
      </Menu>
    </Host>
  );
}
