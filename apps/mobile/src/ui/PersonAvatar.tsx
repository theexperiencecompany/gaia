import { Image } from "expo-image";
import { useState } from "react";
import { StyleSheet, Text, View } from "react-native";
import { fileSource } from "@/lib/api";
import type { UserProfile } from "@/lib/session";
import { GlassSurface } from "./glass";
import { fonts } from "./theme";

const HEADER_SIZE = 44;
/** The glass shows as a rim around the picture. */
const RIM = 0.06;

interface PersonAvatarProps {
  user: Pick<UserProfile, "name" | "email" | "picture">;
  size?: number;
}

/** The signed-in person: their picture, or their initial on GAIA's own colours. */
export function PersonAvatar({ user, size = HEADER_SIZE }: PersonAvatarProps) {
  const [failedPicture, setFailedPicture] = useState<string | null>(null);
  const picture = user.picture === failedPicture ? null : user.picture;
  const inner = size * (1 - 2 * RIM);
  const face = { width: inner, height: inner, borderRadius: inner / 2 };
  const initial = (user.name.trim() || user.email).charAt(0).toUpperCase();
  return (
    <GlassSurface
      interactive
      style={[
        styles.glass,
        { width: size, height: size, borderRadius: size / 2 },
      ]}
    >
      <View style={[styles.face, face]}>
        <Image
          source={require("@/assets/images/login-bands.jpg")}
          style={StyleSheet.absoluteFill}
          contentFit="cover"
          contentPosition="bottom"
        />
        <Text
          style={[styles.initial, { fontSize: inner * 0.44 }]}
          maxFontSizeMultiplier={1}
        >
          {initial}
        </Text>
        {picture ? (
          <Image
            source={fileSource(picture)}
            style={StyleSheet.absoluteFill}
            contentFit="cover"
            transition={150}
            onError={() => setFailedPicture(picture)}
          />
        ) : null}
      </View>
    </GlassSurface>
  );
}

const styles = StyleSheet.create({
  glass: { alignItems: "center", justifyContent: "center" },
  face: {
    alignItems: "center",
    justifyContent: "center",
    overflow: "hidden",
  },
  initial: { color: "#ffffff", fontFamily: fonts.semibold },
});
