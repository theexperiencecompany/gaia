import { Image } from "expo-image";
import { LinearGradient } from "expo-linear-gradient";
import { StyleSheet, View } from "react-native";

function Glow({
  size,
  color,
  style,
}: {
  size: number;
  color: string;
  style: object;
}) {
  return (
    <LinearGradient
      colors={[color, "rgba(0,0,0,0)"]}
      locations={[0, 0.68]}
      start={{ x: 0.5, y: 0.5 }}
      end={{ x: 1, y: 1 }}
      style={[
        {
          position: "absolute",
          width: size,
          height: size,
          borderRadius: size / 2,
        },
        style,
      ]}
    />
  );
}

/** Deep navy canvas with soft aurora glows: something for Liquid Glass to refract. */
export function AuroraBackground({ intensity = 1 }: { intensity?: number }) {
  return (
    <View pointerEvents="none" style={StyleSheet.absoluteFill}>
      <LinearGradient
        colors={["#0a1628", "#070b16", "#04060b"]}
        locations={[0, 0.44, 1]}
        start={{ x: 0.12, y: 0 }}
        end={{ x: 0.88, y: 1 }}
        style={StyleSheet.absoluteFill}
      />
      <Glow
        size={680}
        color="rgba(0,140,255,0.34)"
        style={{ top: -340, left: -200, opacity: 0.9 * intensity }}
      />
      <Glow
        size={600}
        color="rgba(86,92,255,0.22)"
        style={{ top: "30%", right: -300, opacity: 0.85 * intensity }}
      />
      <Glow
        size={560}
        color="rgba(0,187,255,0.15)"
        style={{ bottom: -320, left: -120, opacity: 0.8 * intensity }}
      />
    </View>
  );
}

/** The landing page hero backdrop: alpine-valley wallpaper with top and bottom black fades. */
export function LandingBackground() {
  return (
    <View pointerEvents="none" style={StyleSheet.absoluteFill}>
      <Image
        source={require("@/assets/images/landing-wallpaper.jpg")}
        style={[StyleSheet.absoluteFill, styles.wallpaper]}
        contentFit="cover"
      />
      <LinearGradient
        colors={["rgba(0,0,0,0.72)", "rgba(0,0,0,0)"]}
        style={styles.topFade}
      />
      <LinearGradient
        colors={["rgba(0,0,0,0)", "rgba(0,0,0,0.55)", "rgba(0,0,0,0.96)"]}
        locations={[0, 0.6, 1]}
        style={styles.bottomFade}
      />
    </View>
  );
}

const styles = StyleSheet.create({
  wallpaper: { opacity: 0.8 },
  topFade: { position: "absolute", top: 0, left: 0, right: 0, height: "24%" },
  bottomFade: {
    position: "absolute",
    bottom: 0,
    left: 0,
    right: 0,
    height: "42%",
  },
});
