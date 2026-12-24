import { Pressable, View } from "react-native";
import Animated, {
  interpolate,
  type SharedValue,
  useAnimatedStyle,
  useDerivedValue,
} from "react-native-reanimated";
import type { GaiaIconComponent } from "@/components/icons";
import { haptics } from "@/ui/haptics";
import { themedStyles, useColors } from "@/ui/theme";
import {
  firstPageOf,
  KINDS,
  PAGES,
  pageOfKind,
  TAB_OF_PAGE,
  TABS,
} from "./pages";

const TAB_WIDTH = 66;
const EVERY_PAGE = PAGES.map((_page, index) => index);
const LAST_KIND = KINDS.length - 1;

interface IconProps {
  icon: GaiaIconComponent;
  /** One when the finger is on it, less as it leaves. */
  nearness: SharedValue<number>;
  nth: number;
  rest: string;
  lit: string;
}

/** Drawn twice, the lit one over the other, so its colour follows the finger too. */
function FollowingIcon({ icon: Icon, nearness, nth, rest, lit }: IconProps) {
  const styles = useStyles();
  const over = useAnimatedStyle(() => ({
    opacity: Math.max(0, 1 - Math.abs(nearness.get() - nth)),
  }));
  return (
    <View>
      <Icon size={24} color={rest} />
      <Animated.View style={[styles.over, over]}>
        <Icon size={24} color={lit} />
      </Animated.View>
    </View>
  );
}

interface BarProps {
  /** Which page is on screen, with fractions while a finger moves it. */
  position: SharedValue<number>;
  onGo: (page: number) => void;
}

/** The four tabs, in a pill that floats over the sheet. */
export function TabBar({ position, page, onGo }: BarProps & { page: number }) {
  const styles = useStyles();
  const colors = useColors();
  const at = useDerivedValue(() =>
    interpolate(position.get(), EVERY_PAGE, TAB_OF_PAGE, "clamp"),
  );
  const pill = useAnimatedStyle(() => ({
    transform: [{ translateX: at.get() * TAB_WIDTH }],
  }));
  return (
    <View accessibilityRole="tablist" style={styles.tabs}>
      <Animated.View style={[styles.pill, pill]} />
      {TABS.map(({ tab, label, icon }, nth) => (
        <Pressable
          key={tab}
          testID={`wardrobe-${tab}`}
          accessibilityRole="tab"
          accessibilityLabel={label}
          accessibilityState={{ selected: TAB_OF_PAGE[page] === nth }}
          onPress={() => {
            haptics.selection();
            onGo(firstPageOf(tab));
          }}
          style={styles.tab}
        >
          <FollowingIcon
            icon={icon}
            nearness={at}
            nth={nth}
            rest={colors.textSecondary}
            lit={colors.onContrast}
          />
        </Pressable>
      ))}
    </View>
  );
}

/** The kinds of accessory, there only while the accessories are. */
export function KindBar({
  position,
  isShown,
  onGo,
}: BarProps & { isShown: boolean }) {
  const styles = useStyles();
  const colors = useColors();
  const first = pageOfKind(0);
  const kind = useDerivedValue(() => position.get() - first);
  const bar = useAnimatedStyle(() => ({
    opacity: interpolate(
      position.get(),
      [first - 1, first, first + LAST_KIND, first + LAST_KIND + 1],
      [0, 1, 1, 0],
      "clamp",
    ),
  }));
  return (
    <Animated.View
      pointerEvents={isShown ? "auto" : "none"}
      accessibilityElementsHidden={!isShown}
      importantForAccessibility={isShown ? "auto" : "no-hide-descendants"}
      style={[styles.kinds, bar]}
    >
      {KINDS.map(({ slot, label, icon }, nth) => (
        <Pressable
          key={slot}
          testID={`wardrobe-${slot}`}
          accessibilityRole="button"
          accessibilityLabel={label}
          hitSlop={8}
          onPress={() => {
            haptics.selection();
            onGo(pageOfKind(nth));
          }}
          style={styles.kind}
        >
          <FollowingIcon
            icon={icon}
            nearness={kind}
            nth={nth}
            rest={colors.textMuted}
            lit={colors.text}
          />
        </Pressable>
      ))}
    </Animated.View>
  );
}

const useStyles = themedStyles((colors) => ({
  tabs: {
    flexDirection: "row",
    padding: 7,
    borderRadius: 31,
    backgroundColor: colors.control,
  },
  pill: {
    position: "absolute",
    left: 7,
    top: 7,
    width: TAB_WIDTH,
    height: 48,
    borderRadius: 24,
    backgroundColor: colors.contrast,
  },
  tab: {
    width: TAB_WIDTH,
    height: 48,
    alignItems: "center",
    justifyContent: "center",
  },
  over: { position: "absolute" },
  kinds: {
    position: "absolute",
    top: 0,
    left: 0,
    right: 0,
    flexDirection: "row",
    justifyContent: "space-between",
    paddingTop: 16,
    paddingBottom: 12,
    paddingHorizontal: 24,
    backgroundColor: colors.bgElevated,
  },
  kind: { padding: 4 },
}));
