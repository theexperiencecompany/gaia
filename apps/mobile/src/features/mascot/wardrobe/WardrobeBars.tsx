import { Pressable, View } from "react-native";
import Animated, {
  interpolate,
  interpolateColor,
  type SharedValue,
  useAnimatedStyle,
  useDerivedValue,
} from "react-native-reanimated";
import { GlassPanel } from "@/ui/GlassPanel";
import { haptics } from "@/ui/haptics";
import { fonts, themedStyles, useColors } from "@/ui/theme";
import {
  firstPageOf,
  KINDS,
  PAGES,
  pageOfKind,
  TAB_OF_PAGE,
  TABS,
  type TabIcon,
} from "./pages";

const ICON_PT = 24;
const TAB = { width: 78, height: 52 };
const EVERY_PAGE = PAGES.map((_page, index) => index);
const LAST_KIND = KINDS.length - 1;

interface IconProps {
  icon: TabIcon;
  /** One when the finger is on it, less as it leaves. */
  nearness: SharedValue<number>;
  nth: number;
  rest: string;
  lit: string;
}

/** Drawn twice, in lines and filled, so it fills as the finger comes. */
function FollowingIcon({ icon, nearness, nth, rest, lit }: IconProps) {
  const styles = useStyles();
  const { outline: Outline, filled: Filled } = icon;
  const near = useDerivedValue(() =>
    Math.max(0, 1 - Math.abs(nearness.get() - nth)),
  );
  const under = useAnimatedStyle(() => ({ opacity: 1 - near.get() }));
  const over = useAnimatedStyle(() => ({ opacity: near.get() }));
  return (
    <View>
      <Animated.View style={under}>
        <Outline size={ICON_PT} color={rest} />
      </Animated.View>
      <Animated.View style={[styles.over, over]}>
        <Filled size={ICON_PT} color={lit} />
      </Animated.View>
    </View>
  );
}

interface TabLabelProps extends Omit<IconProps, "icon"> {
  label: string;
}

/** What the tab is called, as bright as its icon. */
function TabLabel({ label, nearness, nth, rest, lit }: TabLabelProps) {
  const styles = useStyles();
  const colour = useAnimatedStyle(() => ({
    color: interpolateColor(
      Math.abs(nearness.get() - nth),
      [0, 1],
      [lit, rest],
    ),
  }));
  return (
    <Animated.Text
      numberOfLines={1}
      maxFontSizeMultiplier={1.1}
      style={[styles.label, colour]}
    >
      {label}
    </Animated.Text>
  );
}

interface BarProps {
  /** Which page is on screen, with fractions while a finger moves it. */
  position: SharedValue<number>;
  onGo: (page: number) => void;
}

/** The four tabs, in glass that floats over the sheet; the one on screen is under a pill of glass that follows the finger. */
export function TabBar({ position, page, onGo }: BarProps & { page: number }) {
  const styles = useStyles();
  const colors = useColors();
  const at = useDerivedValue(() =>
    interpolate(position.get(), EVERY_PAGE, TAB_OF_PAGE, "clamp"),
  );
  const pill = useAnimatedStyle(() => ({
    transform: [{ translateX: at.get() * TAB.width }],
  }));
  return (
    <GlassPanel
      accessibilityRole="tablist"
      solid={colors.control}
      style={styles.tabs}
    >
      <Animated.View pointerEvents="none" style={[styles.pill, pill]}>
        <GlassPanel solid="transparent" style={styles.pillGlass} />
      </Animated.View>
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
            lit={colors.text}
          />
          <TabLabel
            label={label}
            nearness={at}
            nth={nth}
            rest={colors.textSecondary}
            lit={colors.text}
          />
        </Pressable>
      ))}
    </GlassPanel>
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
    padding: 5,
    borderRadius: 31,
    borderCurve: "continuous",
  },
  pill: {
    position: "absolute",
    left: 5,
    top: 5,
    ...TAB,
    borderRadius: 26,
    borderCurve: "continuous",
    // Under the glass too, so the picked tab stands out on any system.
    backgroundColor: colors.surfaceStrong,
  },
  pillGlass: { flex: 1, borderRadius: 26, borderCurve: "continuous" },
  tab: {
    ...TAB,
    gap: 2,
    alignItems: "center",
    justifyContent: "center",
  },
  over: { position: "absolute" },
  label: { fontFamily: fonts.medium, fontSize: 10.5, lineHeight: 13 },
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
