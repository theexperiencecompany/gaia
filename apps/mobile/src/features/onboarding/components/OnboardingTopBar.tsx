import { StyleSheet, View } from "react-native";
import { ProfilePicture } from "@/features/chat/components/chat/ProfilePicture";
import type { UserProfile } from "@/lib/session";
import { BackButton } from "@/ui/BackButton";
import { SystemMenu } from "@/ui/SystemMenu";
import { colors } from "@/ui/theme";

/** The three questions, the plan, the first chat. */
const STEPS = 5;
const SIDE = 44;

interface OnboardingTopBarProps {
  user: UserProfile;
  /** Counted from one. */
  step: number;
  onBack?: () => void;
  onSignOut: () => void;
}

/** Back, how far along, and who is signed in with the way out. */
export function OnboardingTopBar({
  user,
  step,
  onBack,
  onSignOut,
}: OnboardingTopBarProps) {
  return (
    <View style={styles.bar}>
      <View style={styles.side}>
        {onBack ? (
          <BackButton testID="onboarding-back" onPress={onBack} />
        ) : null}
      </View>
      <View
        style={styles.track}
        accessible
        accessibilityRole="progressbar"
        accessibilityLabel={`Step ${step} of ${STEPS}`}
      >
        <View style={[styles.done, { width: `${(step / STEPS) * 100}%` }]} />
      </View>
      <View style={styles.side}>
        <SystemMenu
          accessibilityLabel="Your account"
          trigger={<ProfilePicture user={user} />}
          header={{
            title: "Signed in as",
            subtitle: user.email,
            onPress: () => undefined,
          }}
          sections={[
            {
              id: "account",
              items: [
                {
                  label: "Sign out",
                  icon: "Logout02Icon",
                  isDanger: true,
                  onPress: onSignOut,
                },
              ],
            },
          ]}
        />
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  bar: {
    flexDirection: "row",
    alignItems: "center",
    gap: 16,
    paddingHorizontal: 16,
    paddingVertical: 6,
  },
  side: { width: SIDE, height: SIDE },
  track: {
    flex: 1,
    height: 4,
    borderRadius: 2,
    overflow: "hidden",
    backgroundColor: colors.surfaceStrong,
  },
  done: { height: 4, borderRadius: 2, backgroundColor: colors.accent },
});
