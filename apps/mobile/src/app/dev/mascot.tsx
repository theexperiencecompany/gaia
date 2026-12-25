import { accessoriesIn } from "@gaia/shared/mascot/composeLook";
import {
  ACCESSORY_SLOTS,
  type AccessorySlot,
  DEFAULT_MASCOT,
  EYE_COLOURS,
  EYE_STYLES,
  type MascotLook,
  OUTFITS,
  SKIN_GROUPS,
} from "@gaia/shared/mascot/options";
import {
  MASCOT_STATES,
  type MascotActivity,
  type MascotSky,
} from "@gaia/shared/mascot/state";
import { surpriseLook } from "@gaia/shared/mascot/surpriseLook";
import { Redirect } from "expo-router";
import { useEffect, useMemo, useState } from "react";
import { Image, Pressable, ScrollView, Text, View } from "react-native";
import { SafeAreaView } from "@/components/safe-area-view";
import { Mascot } from "@/features/mascot/components/Mascot";
import type { Gaze } from "@/features/mascot/components/MascotCanvas";
import { MascotStill } from "@/features/mascot/components/MascotStill";
import { Picker } from "@/features/mascot/dev/Picker";
import { useMeasurement } from "@/features/mascot/dev/useMeasurement";
import { useVitals } from "@/features/mascot/dev/useVitals";
import { VitalsTable } from "@/features/mascot/dev/VitalsTable";
import { DEV_SCREENS } from "@/lib/constants";
import { fonts, themedStyles } from "@/ui/theme";

const ALONE_PT = 170;
const TOGETHER_PT = 74;
const STILL_PT = 40;
const NEW_LOOK_MS = 700;
const HELD = Image.resolveAssetSource(
  require("@/assets/icons/gaialogo-mark.png"),
).uri;

const SKINS = SKIN_GROUPS.flatMap(({ skins }) => skins);
const SKIES = ["sunny", "cloudy", "windy", "rain", "storm", "snow"] as const;
const MOODS = [
  "happy",
  "wink",
  "excited",
  "curious",
  "confused",
  "surprised",
  "worried",
  "grumpy",
  "sleepy",
  "shut",
  "hearts",
  "stars",
] as const;
const GAZES: Readonly<Record<string, Gaze>> = {
  left: { x: -1, y: 0 },
  right: { x: 1, y: 0 },
  up: { x: 0, y: -1 },
  down: { x: 0, y: 1 },
};
const EXTRAS = ["24 December", "holds a picture", "drops a picture", "sign"];

const extraOf = (extra: string | null): Partial<MascotActivity> => {
  switch (extra) {
    case "24 December":
      return { date: { day: 24, month: "DEC" }, state: "scheduling" };
    case "holds a picture":
      return { app: HELD };
    case "drops a picture":
      return { dropped: HELD };
    case "sign":
      return { sign: "Back at 6" };
    default:
      return {};
  }
};

/** Everything GAIA can do on this phone, by hand, with what it costs. */
export default function MascotLab() {
  const styles = useStyles();
  const [look, setLook] = useState<MascotLook>(DEFAULT_MASCOT);
  const [state, setState] = useState<MascotActivity["state"]>("idle");
  const [mood, setMood] = useState<string | null>(null);
  const [sky, setSky] = useState<MascotSky | null>(null);
  const [gaze, setGaze] = useState<string | null>(null);
  const [extra, setExtra] = useState<string | null>(null);
  const [count, setCount] = useState("1");
  const vitals = useVitals();
  const { scene, readings, start } = useMeasurement(vitals);

  const isChanging = scene?.isChanging ?? false;
  useEffect(() => {
    if (!isChanging) return;
    const timer = setInterval(() => setLook(surpriseLook), NEW_LOOK_MS);
    return () => clearInterval(timer);
  }, [isChanging]);

  const activity = useMemo<MascotActivity>(
    () => ({
      state: sky ? "weather" : state,
      sky: sky ?? undefined,
      mood: mood ?? undefined,
      ...extraOf(extra),
    }),
    [state, sky, mood, extra],
  );
  if (!DEV_SCREENS) return <Redirect href="/" />;

  const alive = scene?.alive ?? Number(count);
  const wear = (slot: AccessorySlot, id: string | null) =>
    setLook((now) => ({ ...now, [slot]: id }));
  const eyes = EYE_COLOURS.map(({ id }) => id);

  return (
    <SafeAreaView className="flex-1" style={styles.page}>
      <ScrollView contentContainerStyle={styles.content}>
        <View style={styles.stage}>
          {Array.from({ length: alive }, (_, place) => `gaia-${place + 1}`).map(
            (id) => (
              <Mascot
                key={id}
                testID={id}
                label="GAIA"
                isAlive
                isTouchable
                look={look}
                activity={activity}
                gaze={gaze ? GAZES[gaze] : undefined}
                size={alive > 1 ? TOGETHER_PT : ALONE_PT}
              />
            ),
          )}
        </View>
        <View style={styles.buttons}>
          <Pressable
            accessibilityRole="button"
            style={styles.button}
            onPress={start}
          >
            <Text style={styles.buttonLabel}>
              {scene ? scene.name : "Measure"}
            </Text>
          </Pressable>
          <Pressable
            accessibilityRole="button"
            style={styles.button}
            onPress={() => setLook(surpriseLook)}
          >
            <Text style={styles.buttonLabel}>Surprise me</Text>
          </Pressable>
        </View>
        <VitalsTable vitals={vitals} readings={readings} />
        <Picker
          title="Alive"
          options={["1", "3", "6"]}
          value={count}
          onPick={(picked) => setCount(picked ?? "1")}
        />
        <Picker
          title="State"
          options={MASCOT_STATES}
          value={state}
          onPick={(picked) => setState(picked ?? "idle")}
        />
        <Picker title="Mood" options={MOODS} value={mood} onPick={setMood} />
        <Picker title="Weather" options={SKIES} value={sky} onPick={setSky} />
        <Picker
          title="Looks"
          options={Object.keys(GAZES)}
          value={gaze}
          onPick={setGaze}
        />
        <Picker
          title="Holds"
          options={EXTRAS}
          value={extra}
          onPick={setExtra}
        />
        <Picker
          title="Outfit"
          options={OUTFITS.map(({ label }) => label)}
          value={null}
          onPick={(picked) => {
            const outfit = OUTFITS.find(({ label }) => label === picked);
            if (!outfit) return;
            const { label: _, ...worn } = outfit;
            setLook(({ eye_style, eye_colour }) => ({
              eye_style,
              eye_colour,
              ...worn,
            }));
          }}
        />
        <Picker
          title="Skin"
          options={SKINS}
          value={look.skin}
          onPick={(skin) =>
            setLook((now) => ({ ...now, skin: skin ?? DEFAULT_MASCOT.skin }))
          }
        />
        <Picker
          title="Eyes"
          options={EYE_STYLES.map(({ id }) => id)}
          value={look.eye_style}
          onPick={(style) =>
            setLook((now) => ({ ...now, eye_style: style ?? "smooth" }))
          }
        />
        <Picker
          title="Colour"
          options={eyes}
          value={look.eye_colour ?? null}
          onPick={(eye_colour) => setLook((now) => ({ ...now, eye_colour }))}
        />
        {ACCESSORY_SLOTS.map(({ slot, label }) => (
          <Picker
            key={slot}
            title={label}
            options={Object.keys(accessoriesIn(slot))}
            value={look[slot] ?? null}
            onPick={(id) => wear(slot, id)}
          />
        ))}
        <View style={styles.stills}>
          {SKINS.slice(0, scene?.stills ?? SKINS.length).map((skin) => (
            <MascotStill key={skin} look={{ ...look, skin }} size={STILL_PT} />
          ))}
        </View>
      </ScrollView>
    </SafeAreaView>
  );
}

const useStyles = themedStyles((colors) => ({
  page: { backgroundColor: colors.bg },
  content: { gap: 14, paddingBottom: 60 },
  stage: {
    minHeight: 300,
    paddingTop: 60,
    paddingHorizontal: 40,
    flexDirection: "row",
    flexWrap: "wrap",
    alignItems: "center",
    justifyContent: "center",
    gap: 34,
  },
  buttons: { flexDirection: "row", gap: 10, paddingHorizontal: 16 },
  button: {
    flex: 1,
    alignItems: "center",
    paddingVertical: 13,
    borderRadius: 999,
    backgroundColor: colors.contrast,
  },
  buttonLabel: {
    color: colors.onContrast,
    fontFamily: fonts.semibold,
    fontSize: 15,
  },
  stills: {
    flexDirection: "row",
    flexWrap: "wrap",
    gap: 18,
    padding: 24,
  },
}));
