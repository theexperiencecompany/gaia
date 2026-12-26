import { accessoriesIn } from "@gaia/shared/mascot/composeLook";
import {
  EYE_COLOURS,
  EYE_STYLES,
  type EyeColour,
  type MascotLook,
  OUTFITS,
  SKIN_GROUPS,
} from "@gaia/shared/mascot/options";
import { LinearGradient } from "expo-linear-gradient";
import type { ReactNode } from "react";
import { Pressable, ScrollView, Text, View } from "react-native";
import { haptics } from "@/ui/haptics";
import { fonts, themedStyles } from "@/ui/theme";
import { Mascot } from "../components/Mascot";
import { MascotStill } from "../components/MascotStill";
import type { MascotReaction } from "../lib/actor";
import { KINDS, type Page } from "./pages";
import { PAGE_SIDE, Tile, type Touch } from "./Tile";
import { dressedAs, outfitOf, skinName, wearing } from "./worn";

/** The ball in a tile; what wears a hat needs room for it. */
const BALL = { skin: 58, worn: 40, eyes: 84 };
/** A look back at you, whatever was picked. */
const PLEASED = ["delighted", "beam", "amazed", "proud", "wink"] as const;

const [PLAIN, ...PATTERNS] = SKIN_GROUPS;
const glowOf = (eyes: EyeColour) =>
  EYE_COLOURS.find(({ id }) => id === eyes)?.glow ?? "transparent";
const RAINBOW = [
  glowOf("red"),
  glowOf("amber"),
  glowOf("green"),
  glowOf("blue"),
  glowOf("violet"),
] as const;

export interface WardrobePageProps {
  look: MascotLook;
  /** GAIA wears it at once, and looks at what was touched. */
  onPick: (look: MascotLook, reaction: MascotReaction, touch: Touch) => void;
}

const pleased = (): MascotReaction => ({
  mood: PLEASED[Math.floor(Math.random() * PLEASED.length)],
  ms: 800,
});

function Scroller({ children }: { children: ReactNode }) {
  const styles = useStyles();
  return (
    <ScrollView
      contentContainerStyle={styles.scroller}
      showsVerticalScrollIndicator={false}
    >
      {children}
    </ScrollView>
  );
}

function Skins({
  skins,
  look,
  onPick,
}: WardrobePageProps & { skins: readonly MascotLook["skin"][] }) {
  const styles = useStyles();
  return (
    <View style={styles.grid}>
      {skins.map((skin) => (
        <Tile
          key={skin}
          testID={`skin-${skin}`}
          label={skinName(skin)}
          isPicked={skin === look.skin}
          onPick={(touch) => onPick({ ...look, skin }, pleased(), touch)}
        >
          <MascotStill look={{ skin, eye_style: "smooth" }} size={BALL.skin} />
        </Tile>
      ))}
    </View>
  );
}

/** Plain colours, then every pattern further down the same list. */
function ColourPage(props: WardrobePageProps) {
  const styles = useStyles();
  return (
    <Scroller>
      <Skins {...props} skins={PLAIN?.skins ?? []} />
      <Text accessibilityRole="header" style={styles.heading}>
        Patterns
      </Text>
      <Skins {...props} skins={PATTERNS.flatMap(({ skins }) => skins)} />
    </Scroller>
  );
}

/** One place for something to wear; the empty circle takes it off. */
function AccessoryPage({
  kind,
  look,
  onPick,
}: WardrobePageProps & { kind: number }) {
  const styles = useStyles();
  const place = KINDS[kind];
  if (!place) return null;
  const { slot, none } = place;
  const worn = look[slot] ?? null;
  const { skin, eye_style, eye_colour } = look;
  return (
    <Scroller>
      <View style={[styles.grid, styles.underKinds]}>
        <Tile
          testID={`${slot}-none`}
          label={none}
          isPicked={worn === null}
          onPick={(touch) =>
            onPick(
              wearing(look, slot, null),
              { mood: "curious", ms: 500 },
              touch,
            )
          }
        >
          <View style={styles.nothing} />
        </Tile>
        {Object.entries(accessoriesIn(slot)).map(([id, { label }]) => (
          <Tile
            key={id}
            testID={`${slot}-${id}`}
            label={label}
            isPicked={id === worn}
            onPick={(touch) =>
              onPick(wearing(look, slot, id), pleased(), touch)
            }
          >
            <MascotStill
              look={wearing({ skin, eye_style, eye_colour }, slot, id)}
              size={BALL.worn}
            />
          </Tile>
        ))}
      </View>
    </Scroller>
  );
}

interface EyeDotProps {
  colour: EyeColour | null;
  label: string;
  isPicked: boolean;
  onPress: (touch: Touch) => void;
  children: ReactNode;
}

function EyeDot({ colour, label, isPicked, onPress, children }: EyeDotProps) {
  const styles = useStyles();
  return (
    <Pressable
      testID={`eyes-${colour ?? "matching"}`}
      accessibilityRole="button"
      accessibilityLabel={label}
      accessibilityState={{ selected: isPicked }}
      hitSlop={6}
      onPress={({ nativeEvent }) => {
        haptics.selection();
        onPress(nativeEvent);
      }}
      style={[styles.ring, isPicked && styles.ringPicked]}
    >
      <View style={styles.dot}>{children}</View>
    </Pressable>
  );
}

/** How its eyes are drawn, both alive, and what they glow. */
function EyesPage({
  look,
  onPick,
  isActive,
}: WardrobePageProps & { isActive: boolean }) {
  const styles = useStyles();
  const glow = (eye_colour: EyeColour | null, touch: Touch) =>
    onPick({ ...look, eye_colour }, pleased(), touch);
  const mine = look.eye_colour ?? null;
  return (
    <Scroller>
      <View style={styles.eyes}>
        {EYE_STYLES.map(({ id }) => {
          const isPicked = id === look.eye_style;
          const label = id === "pixel" ? "Pixel" : "Smooth";
          return (
            <Pressable
              key={id}
              testID={`eyes-${id}`}
              accessibilityRole="button"
              accessibilityLabel={`${label} eyes`}
              accessibilityState={{ selected: isPicked }}
              onPress={({ nativeEvent }) => {
                haptics.selection();
                onPick({ ...look, eye_style: id }, pleased(), nativeEvent);
              }}
              style={[styles.eyeStyle, isPicked && styles.eyeStylePicked]}
            >
              <Mascot
                label=""
                look={{
                  skin: look.skin,
                  eye_style: id,
                  eye_colour: look.eye_colour,
                }}
                size={BALL.eyes}
                isAlive={isActive}
              />
              <Text style={styles.eyeLabel}>{label}</Text>
            </Pressable>
          );
        })}
      </View>
      <View style={styles.dots}>
        <EyeDot
          colour={null}
          label="Match its colour"
          isPicked={mine === null}
          onPress={(touch) => glow(null, touch)}
        >
          <LinearGradient
            colors={RAINBOW}
            start={{ x: 0, y: 0 }}
            end={{ x: 1, y: 1 }}
            style={styles.fill}
          />
        </EyeDot>
        {EYE_COLOURS.map(({ id, label, glow: colour }) => (
          <EyeDot
            key={id}
            colour={id}
            label={label}
            isPicked={mine === id}
            onPress={(touch) => glow(id, touch)}
          >
            <View style={[styles.fill, { backgroundColor: colour }]} />
          </EyeDot>
        ))}
      </View>
    </Scroller>
  );
}

/** Whole outfits in one tap. */
function LooksPage({ look, onPick }: WardrobePageProps) {
  const styles = useStyles();
  const worn = outfitOf(look);
  const { eye_style, eye_colour } = look;
  return (
    <Scroller>
      <View style={styles.grid}>
        {OUTFITS.map((outfit) => (
          <Tile
            key={outfit.label}
            testID={`look-${outfit.label}`}
            label={outfit.label}
            isPicked={outfit === worn}
            onPick={(touch) =>
              onPick(dressedAs(look, outfit), pleased(), touch)
            }
          >
            <MascotStill
              look={dressedAs(
                { skin: outfit.skin, eye_style, eye_colour },
                outfit,
              )}
              size={BALL.worn}
            />
          </Tile>
        ))}
      </View>
    </Scroller>
  );
}

/** What one swipe brings. */
export function WardrobePage({
  page,
  isActive,
  ...props
}: WardrobePageProps & { page: Page; isActive: boolean }) {
  switch (page.tab) {
    case "colour":
      return <ColourPage {...props} />;
    case "accessories":
      return <AccessoryPage {...props} kind={page.kind} />;
    case "eyes":
      return <EyesPage {...props} isActive={isActive} />;
    case "looks":
      return <LooksPage {...props} />;
  }
}

const useStyles = themedStyles((colors) => ({
  // Its end scrolls clear of the tab bar that floats over it.
  scroller: {
    paddingTop: 18,
    paddingHorizontal: PAGE_SIDE,
    paddingBottom: 130,
  },
  grid: { flexDirection: "row", flexWrap: "wrap", rowGap: 6 },
  underKinds: { paddingTop: 42 },
  heading: {
    marginTop: 20,
    marginBottom: 10,
    marginLeft: 8,
    color: colors.textSecondary,
    fontFamily: fonts.semibold,
    fontSize: 15,
  },
  nothing: {
    width: 44,
    height: 44,
    borderRadius: 22,
    borderWidth: 2.5,
    borderColor: colors.textMuted,
  },
  eyes: { flexDirection: "row", justifyContent: "center", gap: 22 },
  eyeStyle: {
    width: 128,
    paddingTop: 22,
    paddingBottom: 14,
    alignItems: "center",
    gap: 14,
    borderRadius: 34,
    borderCurve: "continuous",
  },
  eyeStylePicked: { backgroundColor: colors.bubble },
  eyeLabel: { color: colors.text, fontFamily: fonts.medium, fontSize: 14 },
  dots: {
    flexDirection: "row",
    justifyContent: "center",
    gap: 5,
    marginTop: 24,
  },
  ring: {
    padding: 3,
    borderRadius: 22,
    borderWidth: 2.5,
    borderColor: "transparent",
  },
  ringPicked: { borderColor: colors.contrast },
  dot: {
    width: 30,
    height: 30,
    borderRadius: 15,
    borderWidth: 1,
    borderColor: colors.hairlineStrong,
    overflow: "hidden",
  },
  fill: { flex: 1 },
}));
