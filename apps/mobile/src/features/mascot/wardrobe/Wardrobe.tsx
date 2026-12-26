import type { Mascot } from "@gaia/shared/api/generated";
import {
  MASCOT_NAME_MAX_LENGTH,
  type MascotLook,
} from "@gaia/shared/mascot/options";
import { useState } from "react";
import { Text, View } from "react-native";
import Animated, {
  useAnimatedRef,
  useDerivedValue,
  useScrollOffset,
} from "react-native-reanimated";
import {
  useSafeAreaFrame,
  useSafeAreaInsets,
} from "react-native-safe-area-context";
import { Cancel01Icon } from "@/components/icons";
import { GlassIconButton } from "@/ui/GlassIconButton";
import { MainButton } from "@/ui/MainButton";
import { NameField } from "@/ui/NameField";
import { fonts, themedStyles } from "@/ui/theme";
import type { Reacts } from "../hooks/useActing";
import type { MascotReaction } from "../lib/actor";
import { firstPageOf, PAGES } from "./pages";
import type { Touch } from "./Tile";
import { KindBar, TabBar } from "./WardrobeBars";
import { WardrobePage } from "./WardrobePages";
import { pickedOn } from "./worn";

/** What GAIA does while its name is written, and once it has one. */
const NAMING = {
  letter: [
    { mood: "excited", ms: 350 },
    { mood: "hopeful", ms: 1200 },
  ],
  start: { mood: "hopeful", ms: 1500 },
  named: { mood: "beam", ms: 700 },
} as const satisfies Record<string, MascotReaction | readonly MascotReaction[]>;

interface WardrobeProps {
  /** What it has on now; every pick is a new one, worn at once. */
  mascot: Mascot;
  onChange: (mascot: Mascot) => void;
  react: Reacts;
  /** Where the name goes under GAIA, and where the sheet starts, from the top of the screen. */
  nameTop: number;
  sheetTop: number;
  /** Leaves without keeping any of it. */
  onClose: () => void;
  onDone: () => void;
}

/** Everything GAIA can wear, under the GAIA that wears it: swipe through it, and see each pick at once. */
export function Wardrobe({
  mascot,
  onChange,
  react,
  nameTop,
  sheetTop,
  onClose,
  onDone,
}: WardrobeProps) {
  const styles = useStyles();
  const { width } = useSafeAreaFrame();
  const { top, bottom } = useSafeAreaInsets();
  const pager = useAnimatedRef<Animated.ScrollView>();
  const offset = useScrollOffset(pager);
  const position = useDerivedValue(() => offset.get() / width);
  const [index, setIndex] = useState(() => firstPageOf("colour"));
  // A page is drawn when it is next to the one on screen, and stays once it was.
  const [drawn, setDrawn] = useState<ReadonlySet<number>>(
    () => new Set([index, index + 1]),
  );
  const page = PAGES[index] ?? PAGES[0];

  const arriveAt = (next: number) => {
    setDrawn((before) => new Set([...before, next - 1, next, next + 1]));
    setIndex(next);
  };
  const go = (next: number) => {
    arriveAt(next);
    pager.current?.scrollTo({ x: next * width, animated: true });
  };
  const pick = (look: MascotLook, reaction: MascotReaction, touch: Touch) => {
    onChange({ ...mascot, ...look, name: mascot.name });
    react(reaction, touch);
  };
  const name = mascot.name.trim();

  return (
    <View style={styles.wardrobe} pointerEvents="box-none">
      <View style={[styles.naming, { top: nameTop }]} pointerEvents="box-none">
        <NameField
          testID="wardrobe-name"
          label="Its name"
          value={mascot.name}
          maxLength={MASCOT_NAME_MAX_LENGTH}
          onFocus={() => react(NAMING.start)}
          onChange={(next) => {
            onChange({ ...mascot, name: next });
            react(NAMING.letter);
          }}
          onBlur={() => react(NAMING.named)}
        />
        <Text
          accessibilityLiveRegion="polite"
          testID="wardrobe-picked"
          style={styles.picked}
        >
          {page ? pickedOn(page, mascot) : ""}
        </Text>
      </View>
      <View style={[styles.sheet, { top: sheetTop }]}>
        <Animated.ScrollView
          ref={pager}
          horizontal
          pagingEnabled
          showsHorizontalScrollIndicator={false}
          scrollEventThrottle={1}
          onMomentumScrollEnd={({ nativeEvent }) =>
            arriveAt(Math.round(nativeEvent.contentOffset.x / width))
          }
        >
          {PAGES.map((each, nth) => (
            <View
              key={each.tab === "accessories" ? `kind-${each.kind}` : each.tab}
              style={{ width }}
            >
              {drawn.has(nth) ? (
                <WardrobePage
                  page={each}
                  isActive={nth === index}
                  look={mascot}
                  onPick={pick}
                />
              ) : null}
            </View>
          ))}
        </Animated.ScrollView>
        <KindBar
          position={position}
          isShown={page?.tab === "accessories"}
          onGo={go}
        />
      </View>
      <View style={[styles.tabs, { bottom: Math.max(bottom, 14) }]}>
        <TabBar position={position} page={index} onGo={go} />
      </View>
      <View
        style={[styles.actions, { top: top + 19 }]}
        pointerEvents="box-none"
      >
        <GlassIconButton
          testID="wardrobe-close"
          icon={Cancel01Icon}
          accessibilityLabel="Close"
          onPress={onClose}
        />
        <MainButton
          testID="wardrobe-done"
          label="Done"
          isCompact
          isDisabled={name === ""}
          onPress={onDone}
        />
      </View>
    </View>
  );
}

const useStyles = themedStyles((colors) => ({
  wardrobe: { position: "absolute", top: 0, left: 0, right: 0, bottom: 0 },
  naming: { position: "absolute", left: 0, right: 0, alignItems: "center" },
  picked: {
    color: colors.textSecondary,
    fontFamily: fonts.regular,
    fontSize: 15,
  },
  sheet: {
    position: "absolute",
    left: 0,
    right: 0,
    bottom: 0,
    borderTopLeftRadius: 34,
    borderTopRightRadius: 34,
    borderCurve: "continuous",
    backgroundColor: colors.bgElevated,
    overflow: "hidden",
  },
  tabs: { position: "absolute", left: 0, right: 0, alignItems: "center" },
  actions: {
    position: "absolute",
    left: 14,
    right: 14,
    flexDirection: "row",
    justifyContent: "space-between",
  },
}));
