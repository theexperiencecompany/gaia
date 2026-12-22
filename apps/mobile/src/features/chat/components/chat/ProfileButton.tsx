import { Image } from "expo-image";
import { Pressable, StyleSheet, Text, View } from "react-native";
import type { UserProfile } from "@/lib/session";
import { haptics } from "@/ui/haptics";
import { colors, fonts } from "@/ui/theme";

interface ProfileButtonProps {
  user: UserProfile;
  onPress: () => void;
}

const SIZE = 44;

/** The user's picture; it leads to settings. */
export function ProfileButton({ user, onPress }: ProfileButtonProps) {
  return (
    <Pressable
      testID="sidebar-profile"
      accessibilityRole="button"
      accessibilityLabel="Settings"
      hitSlop={8}
      onPress={() => {
        haptics.tap();
        onPress();
      }}
      style={({ pressed }) => ({ opacity: pressed ? 0.7 : 1 })}
    >
      {user.picture ? (
        <Image source={user.picture} style={styles.avatar} contentFit="cover" />
      ) : (
        <View style={[styles.avatar, styles.initial]}>
          <Text style={styles.letter}>
            {(user.name.trim()[0] ?? "G").toUpperCase()}
          </Text>
        </View>
      )}
    </Pressable>
  );
}

const styles = StyleSheet.create({
  avatar: { width: SIZE, height: SIZE, borderRadius: SIZE / 2 },
  initial: {
    alignItems: "center",
    justifyContent: "center",
    backgroundColor: colors.surfaceStrong,
  },
  letter: { color: colors.text, fontFamily: fonts.semibold, fontSize: 17 },
});
