import type { PersonalizationResponse } from "@gaia/shared/api/generated";
import {
  getHouseImage,
  STAMP_HEIGHT,
  STAMP_OUTLINE,
  STAMP_WIDTH,
} from "@gaia/shared/settings";
import { Image } from "expo-image";
import { useState } from "react";
import { Pressable, ScrollView, StyleSheet, Text, View } from "react-native";
import Animated, {
  interpolate,
  useAnimatedStyle,
  useSharedValue,
  withSpring,
} from "react-native-reanimated";
import Svg, { ClipPath, Defs, Path, Image as SvgImage } from "react-native-svg";
import { webUrl } from "@/lib/constants";
import { haptics } from "@/ui/haptics";
import { fonts } from "@/ui/theme";

const WIDTH = 310;
const HEIGHT = (WIDTH * STAMP_HEIGHT) / STAMP_WIDTH;
const PERSPECTIVE = 1200;

type Card = Pick<
  PersonalizationResponse,
  | "house"
  | "name"
  | "personality_phrase"
  | "user_bio"
  | "account_number"
  | "member_since"
  | "overlay_color"
  | "overlay_opacity"
>;

/** The card's stamp: its theme's picture, torn from a sheet, tinted as the user chose on the web. */
function Paper({ card }: { card: Card }) {
  const isGradient = card.overlay_color.includes("gradient(");
  return (
    <>
      <Svg
        viewBox={`0 0 ${STAMP_WIDTH} ${STAMP_HEIGHT}`}
        style={StyleSheet.absoluteFill}
      >
        <Defs>
          <ClipPath id="stamp">
            <Path d={STAMP_OUTLINE} />
          </ClipPath>
        </Defs>
        <SvgImage
          href={{ uri: webUrl(getHouseImage(card.house)) }}
          width={STAMP_WIDTH}
          height={STAMP_HEIGHT}
          preserveAspectRatio="xMidYMid slice"
          clipPath="url(#stamp)"
        />
      </Svg>
      <View
        style={[
          styles.tint,
          { opacity: card.overlay_opacity / 100 },
          isGradient
            ? { experimental_backgroundImage: card.overlay_color }
            : { backgroundColor: card.overlay_color },
        ]}
      />
      <View style={styles.border} />
    </>
  );
}

function Front({ card }: { card: Card }) {
  return (
    <>
      <View style={styles.logo}>
        <Image
          source={require("../../../../assets/icons/gaia-wordmark.png")}
          style={styles.wordmark}
          contentFit="contain"
        />
      </View>
      <View style={styles.panel}>
        <Text style={styles.name} numberOfLines={2}>
          {card.name}
        </Text>
        <Text style={styles.phrase}>{card.personality_phrase}</Text>
        <Text style={styles.number}>USER #{card.account_number}</Text>
        <Text style={styles.fine}>{card.member_since.toUpperCase()}</Text>
      </View>
    </>
  );
}

function Back({ card }: { card: Card }) {
  return (
    <>
      <View style={[styles.panel, styles.bio]}>
        <Text style={styles.backName}>{card.name}</Text>
        <Text style={styles.phrase}>{card.personality_phrase}</Text>
        <ScrollView showsVerticalScrollIndicator={false}>
          <Text style={styles.bioText}>
            {card.user_bio || "Your bio fills in as GAIA gets to know you."}
          </Text>
        </ScrollView>
      </View>
      <View style={[styles.panel, styles.footer]}>
        <View>
          <Text style={styles.fine}>MEMBER SINCE</Text>
          <Text style={styles.number}>{card.member_since.toUpperCase()}</Text>
        </View>
        <View style={styles.right}>
          <Text style={styles.fine}>USER ID</Text>
          <Text style={styles.number}>#{card.account_number}</Text>
        </View>
      </View>
    </>
  );
}

/** Web's GAIA card: tap to turn it over. */
export function ProfileCard({ card }: { card: Card }) {
  const [isFlipped, setIsFlipped] = useState(false);
  const turn = useSharedValue(0);
  const front = useAnimatedStyle(() => ({
    transform: [
      { perspective: PERSPECTIVE },
      { rotateY: `${interpolate(turn.value, [0, 1], [0, 180])}deg` },
    ],
  }));
  const back = useAnimatedStyle(() => ({
    transform: [
      { perspective: PERSPECTIVE },
      { rotateY: `${interpolate(turn.value, [0, 1], [180, 360])}deg` },
    ],
  }));
  const flip = () => {
    haptics.tap();
    setIsFlipped(!isFlipped);
    turn.value = withSpring(isFlipped ? 0 : 1, { damping: 18, stiffness: 110 });
  };
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={`Your GAIA card, ${isFlipped ? "back" : "front"}. Tap to turn it over.`}
      onPress={flip}
      style={styles.card}
    >
      <Animated.View style={[styles.face, front]}>
        <Paper card={card} />
        <View style={styles.content}>
          <Front card={card} />
        </View>
      </Animated.View>
      <Animated.View
        style={[styles.face, back]}
        pointerEvents={isFlipped ? "box-none" : "none"}
      >
        <Paper card={card} />
        <View style={styles.content} pointerEvents="box-none">
          <Back card={card} />
        </View>
      </Animated.View>
    </Pressable>
  );
}

const WHITE = "#ffffff";
const FAINT = "rgba(255,255,255,0.65)";

const styles = StyleSheet.create({
  card: { width: WIDTH, height: HEIGHT },
  face: { ...StyleSheet.absoluteFill, backfaceVisibility: "hidden" },
  tint: { ...StyleSheet.absoluteFill, margin: 10, mixBlendMode: "overlay" },
  border: {
    ...StyleSheet.absoluteFill,
    margin: 20,
    borderWidth: 3,
    borderColor: "rgba(255,255,255,0.92)",
  },
  content: { flex: 1, padding: 34, justifyContent: "space-between", gap: 10 },
  logo: {
    alignSelf: "flex-start",
    paddingHorizontal: 12,
    paddingVertical: 8,
    borderRadius: 20,
    backgroundColor: "rgba(0,0,0,0.28)",
  },
  wordmark: { width: 84, height: 24 },
  panel: {
    padding: 14,
    gap: 3,
    borderRadius: 16,
    backgroundColor: "rgba(0,0,0,0.5)",
  },
  bio: { flex: 1 },
  footer: { flexDirection: "row", justifyContent: "space-between" },
  right: { alignItems: "flex-end" },
  name: { color: WHITE, fontFamily: fonts.semibold, fontSize: 30 },
  backName: { color: WHITE, fontFamily: fonts.semibold, fontSize: 22 },
  phrase: {
    color: WHITE,
    fontFamily: fonts.regular,
    fontSize: 15,
    fontStyle: "italic",
    marginBottom: 12,
  },
  bioText: {
    color: "rgba(255,255,255,0.9)",
    fontFamily: fonts.regular,
    fontSize: 14,
    lineHeight: 20,
  },
  number: { color: WHITE, fontFamily: fonts.mono, fontSize: 14 },
  fine: { color: FAINT, fontFamily: fonts.mono, fontSize: 12 },
});
