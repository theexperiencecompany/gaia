import type { Reaction } from "@gaia/shared/api/generated";
import {
  REACTION_BADGE_HEIGHT_PX,
  REACTION_EMOJI_PX,
  REACTION_OVERHANG_SIDE_PX,
  REACTION_OVERHANG_TOP_PX,
  REACTION_RING_PX,
  REACTION_TAIL,
} from "@gaia/shared/constants/reaction-badge";
import { Text, View } from "react-native";
import Animated, { ZoomIn } from "react-native-reanimated";
import { themedStyles } from "@/ui/theme";

/** GAIA's tapback on the user's bubble: a badge on its top left corner, its tail pointing in. */
export function MessageReaction({ reaction }: { reaction: Reaction }) {
  const styles = useStyles();
  return (
    <Animated.View
      accessibilityLabel={`Reaction: ${reaction.emoji}`}
      entering={ZoomIn.duration(300)}
      style={styles.root}
    >
      <View style={styles.badge}>
        <Text style={styles.emoji}>{reaction.emoji}</Text>
      </View>
      {REACTION_TAIL.map(({ size, edge, top }) => (
        <View
          key={top}
          style={[
            styles.dot,
            {
              width: size,
              height: size,
              borderRadius: size / 2,
              top,
              right: edge,
            },
          ]}
        />
      ))}
    </Animated.View>
  );
}

const useStyles = themedStyles((colors) => ({
  root: {
    position: "absolute",
    zIndex: 10,
    top: -REACTION_OVERHANG_TOP_PX - REACTION_RING_PX,
    left: -REACTION_OVERHANG_SIDE_PX - REACTION_RING_PX,
  },
  badge: {
    height: REACTION_BADGE_HEIGHT_PX + REACTION_RING_PX * 2,
    minWidth: REACTION_BADGE_HEIGHT_PX + REACTION_RING_PX * 2,
    alignItems: "center",
    justifyContent: "center",
    borderRadius: REACTION_BADGE_HEIGHT_PX,
    borderWidth: REACTION_RING_PX,
    borderColor: colors.bg,
    backgroundColor: colors.control,
  },
  dot: { position: "absolute", backgroundColor: colors.control },
  emoji: { fontSize: REACTION_EMOJI_PX },
}));
