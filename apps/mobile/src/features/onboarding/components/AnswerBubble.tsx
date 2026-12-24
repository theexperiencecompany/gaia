import { useLayoutEffect } from "react";
import Animated, {
  useAnimatedStyle,
  useSharedValue,
  withSpring,
} from "react-native-reanimated";
import { UserBubble } from "@/features/chat/components/chat/UserBubble";
import { appears, fadesIn, useMotion } from "../motion";
import { ThreadRow } from "./ThreadRow";

/** How far a chosen answer was from the place its message takes. */
export interface Takeoff {
  x: number;
  y: number;
}

interface AnswerBubbleProps {
  text: string;
  canStart: boolean;
  /** Set when the message is an answer they just tapped: it starts out where the answer was. */
  from?: Takeoff;
}

/** What the person answered, as their message. */
export function AnswerBubble({ text, canStart, from }: AnswerBubbleProps) {
  const motion = useMotion();
  const { travel, isStill } = motion;
  const isFlying = from !== undefined && !isStill;
  const away = useSharedValue(isFlying ? 1 : 0);
  useLayoutEffect(() => {
    away.set(withSpring(0, travel));
  }, [away, travel]);
  const x = from?.x ?? 0;
  const y = from?.y ?? 0;
  const style = useAnimatedStyle(() => ({
    transform: [{ translateX: away.get() * x }, { translateY: away.get() * y }],
  }));
  return (
    <ThreadRow canStart={canStart}>
      <Animated.View style={style}>
        <Animated.View entering={isFlying ? fadesIn(motion) : appears(motion)}>
          <UserBubble text={text} withPrev={false} withNext={false} />
        </Animated.View>
      </Animated.View>
    </ThreadRow>
  );
}
