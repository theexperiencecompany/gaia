import { Image } from "expo-image";
import { Text, View } from "react-native";
import { fileSource } from "@/lib/api";
import type { UserProfile } from "@/lib/session";
import { fonts, themedStyles } from "@/ui/theme";

const SIZE = 44;

/** The user's picture, or their initial without one. */
export function ProfilePicture({ user }: { user: UserProfile }) {
  const styles = useStyles();
  if (user.picture)
    return (
      <Image
        source={fileSource(user.picture)}
        style={styles.avatar}
        contentFit="cover"
      />
    );
  return (
    <View style={[styles.avatar, styles.initial]}>
      <Text style={styles.letter}>
        {(user.name.trim()[0] ?? "G").toUpperCase()}
      </Text>
    </View>
  );
}

const useStyles = themedStyles((colors) => ({
  avatar: { width: SIZE, height: SIZE, borderRadius: SIZE / 2 },
  initial: {
    alignItems: "center",
    justifyContent: "center",
    backgroundColor: colors.surfaceStrong,
  },
  letter: { color: colors.text, fontFamily: fonts.semibold, fontSize: 17 },
}));
