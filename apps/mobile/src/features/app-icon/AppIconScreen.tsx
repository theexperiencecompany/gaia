import type { MascotLook } from "@gaia/shared/mascot/options";
import { Image } from "expo-image";
import { memo, useState } from "react";
import { Pressable, Text, View } from "react-native";
import Animated from "react-native-reanimated";
import { useSafeAreaFrame } from "react-native-safe-area-context";
import { toast } from "sonner-native";
import { appears, useMotion } from "@/features/onboarding/motion";
import { SettingsGroup } from "@/features/settings/components/SettingsGroup";
import { SettingsScreen } from "@/features/settings/components/SettingsScreen";
import { SettingsSwitchRow } from "@/features/settings/components/SettingsSwitchRow";
import {
  FloatingFooter,
  FooterSpacer,
  useFooterSpace,
} from "@/ui/FloatingFooter";
import { haptics } from "@/ui/haptics";
import { MainButton } from "@/ui/MainButton";
import { fonts, themedStyles } from "@/ui/theme";
import { saveIcon, useAppIconStore } from "./app-icon-store";
import { APP_ICON_GROUPS, APP_ICONS, type AppIcon } from "./catalog";
import { closestIcon } from "./closest-icon";

const COLUMNS = 4;
/** Beside a settings page, to the edge of the screen. */
const PAGE_SIDE = 16;
/** A home screen icon's own corner, as a share of its width. */
const CORNER = 0.225;
const SHOWN_PT = 104;
/** What is round the picture in a tile, on each side. */
const TILE = { padding: 4, ring: 2, ringPadding: 4 };
const TILE_ROOM = TILE.padding + TILE.ring + TILE.ringPadding;

/** Kept decoded, so one that is on the page already shows large at once. */
const KEPT = "memory-disk";

interface IconTileProps {
  icon: AppIcon;
  isPicked: boolean;
  isDisabled: boolean;
  onPick: (id: string) => void;
}

/** An app icon as it looks on a home screen. */
function IconPicture({ icon, size }: { icon: AppIcon; size: number }) {
  const styles = useStyles();
  const corner = { borderRadius: size * CORNER };
  return (
    <View style={{ width: size, height: size }}>
      <Image
        source={icon.picture}
        cachePolicy={KEPT}
        style={[styles.picture, corner]}
      />
      <View pointerEvents="none" style={[styles.edge, corner]} />
    </View>
  );
}

const IconTile = memo(function IconTile({
  icon,
  isPicked,
  isDisabled,
  onPick,
}: IconTileProps) {
  const styles = useStyles();
  // In points: a share of the row with a fixed shape is laid out too low.
  const side = (useSafeAreaFrame().width - 2 * PAGE_SIDE) / COLUMNS;
  return (
    <Pressable
      testID={`app-icon-${icon.id}`}
      accessibilityRole="button"
      accessibilityLabel={icon.label}
      accessibilityState={{ selected: isPicked, disabled: isDisabled }}
      disabled={isDisabled}
      onPress={() => {
        haptics.selection();
        if (!isPicked) onPick(icon.id);
      }}
      style={({ pressed }) => [
        styles.tile,
        { width: side, height: side },
        pressed && styles.pressed,
      ]}
    >
      <View style={[styles.ring, isPicked && styles.ringPicked]}>
        <IconPicture icon={icon} size={side - 2 * TILE_ROOM} />
      </View>
    </Pressable>
  );
});

/** What they chose here; it is not on the phone before they save it. */
interface Choice {
  id: string;
  isMatching: boolean;
}

/** Which GAIA is on the home screen: the one most like theirs, or any they pick. */
export function AppIconScreen({ look }: { look: MascotLook }) {
  const styles = useStyles();
  const motion = useMotion();
  const space = useFooterSpace();
  const store = useAppIconStore();
  const canChange = store.changer !== null;
  const [choice, setChoice] = useState<Choice | null>(null);
  const [isSaving, setIsSaving] = useState(false);
  const [pick] = useState(
    () => (id: string) => setChoice({ id, isMatching: false }),
  );
  const isMatching = (choice ?? store).isMatching;
  const shown =
    isMatching || !canChange
      ? closestIcon(look)
      : APP_ICONS.find(({ id }) => id === (choice?.id ?? store.icon));
  const isUnsaved =
    canChange &&
    shown !== undefined &&
    (shown.id !== store.icon || isMatching !== store.isMatching);

  const save = async () => {
    if (!shown || isSaving) return;
    setIsSaving(true);
    try {
      await saveIcon(shown.id, isMatching);
      haptics.success();
    } catch (error) {
      console.warn("[app-icon] not changed:", error);
      toast.error("Your phone didn't change the icon. Try again in a moment.");
    } finally {
      setIsSaving(false);
    }
  };

  return (
    <View style={styles.page}>
      <SettingsScreen title="App icon" testID="app-icon-screen">
        <View style={styles.shown}>
          {shown ? <IconPicture icon={shown} size={SHOWN_PT} /> : null}
          <Text testID="app-icon-name" style={styles.name}>
            {shown?.label}
          </Text>
          {canChange ? null : (
            <Text testID="app-icon-needs-update" style={styles.needsUpdate}>
              Changing the icon needs the next version of the app. This is the
              one closest to your GAIA.
            </Text>
          )}
        </View>
        <SettingsGroup footer="Your phone tells you each time the icon changes.">
          <SettingsSwitchRow
            testID="app-icon-match"
            label="Match my GAIA"
            detail="Changes when your GAIA does"
            isDisabled={!canChange}
            value={isMatching}
            onChange={(isOn) =>
              setChoice({ id: shown?.id ?? store.icon, isMatching: isOn })
            }
          />
        </SettingsGroup>
        {APP_ICON_GROUPS.map(({ label, icons }) => (
          <View key={label} style={styles.group}>
            <Text accessibilityRole="header" style={styles.groupLabel}>
              {label}
            </Text>
            <View style={styles.grid}>
              {icons.map((icon) => (
                <IconTile
                  key={icon.id}
                  icon={icon}
                  isPicked={icon.id === shown?.id}
                  isDisabled={!canChange}
                  onPick={pick}
                />
              ))}
            </View>
          </View>
        ))}
        {isUnsaved ? <FooterSpacer {...space} /> : null}
      </SettingsScreen>
      <FloatingFooter space={space}>
        {isUnsaved ? (
          <Animated.View entering={appears(motion)}>
            <MainButton
              testID="app-icon-save"
              label="Save"
              isDisabled={isSaving}
              onPress={() => void save()}
            />
          </Animated.View>
        ) : null}
      </FloatingFooter>
    </View>
  );
}

const useStyles = themedStyles((colors) => ({
  page: { flex: 1 },
  shown: { alignItems: "center", gap: 12, paddingTop: 4 },
  name: { color: colors.text, fontFamily: fonts.semibold, fontSize: 19 },
  needsUpdate: {
    maxWidth: 300,
    color: colors.textSecondary,
    fontFamily: fonts.regular,
    fontSize: 15,
    lineHeight: 21,
    textAlign: "center",
  },
  group: { gap: 8 },
  groupLabel: {
    paddingHorizontal: 4,
    color: colors.textSecondary,
    fontFamily: fonts.medium,
    fontSize: 14,
  },
  grid: { flexDirection: "row", flexWrap: "wrap" },
  tile: { padding: TILE.padding },
  pressed: { transform: [{ scale: 0.95 }] },
  ring: {
    flex: 1,
    padding: TILE.ringPadding,
    borderRadius: 22,
    borderCurve: "continuous",
    borderWidth: TILE.ring,
    borderColor: "transparent",
  },
  ringPicked: { borderColor: colors.contrast },
  picture: { flex: 1, borderCurve: "continuous" },
  edge: {
    position: "absolute",
    inset: 0,
    borderCurve: "continuous",
    borderWidth: 1,
    borderColor: colors.iconEdge,
  },
}));
