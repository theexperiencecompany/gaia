import type { MascotLook } from "@gaia/shared/mascot/options";
import { Image } from "expo-image";
import { Pressable, Text, View } from "react-native";
import { useSafeAreaFrame } from "react-native-safe-area-context";
import { toast } from "sonner-native";
import { SettingsGroup } from "@/features/settings/components/SettingsGroup";
import { SettingsScreen } from "@/features/settings/components/SettingsScreen";
import { SettingsSwitchRow } from "@/features/settings/components/SettingsSwitchRow";
import { haptics } from "@/ui/haptics";
import { fonts, themedStyles } from "@/ui/theme";
import { matchMyGaia, pickIcon, useAppIconStore } from "./app-icon-store";
import { APP_ICON_GROUPS, APP_ICONS, type AppIcon } from "./catalog";
import { closestIcon } from "./closest-icon";

const COLUMNS = 4;
/** Beside a settings page, to the edge of the screen. */
const PAGE_SIDE = 16;
/** A home screen icon's own corner, as a share of its width. */
const CORNER = 0.225;
const SHOWN_PT = 104;

const orSay = (changing: Promise<void>) =>
  void changing.catch((error: unknown) => {
    console.warn("[app-icon] not changed:", error);
    toast.error("Your phone didn't change the icon. Try again in a moment.");
  });

interface IconTileProps {
  icon: AppIcon;
  isPicked: boolean;
  isDisabled: boolean;
  onPick: () => void;
}

function IconTile({ icon, isPicked, isDisabled, onPick }: IconTileProps) {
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
        onPick();
      }}
      style={({ pressed }) => [
        styles.tile,
        { width: side, height: side },
        pressed && styles.pressed,
      ]}
    >
      <View style={[styles.ring, isPicked && styles.ringPicked]}>
        <Image source={icon.picture} style={styles.picture} />
      </View>
    </Pressable>
  );
}

/** Which GAIA is on the home screen: the one most like theirs, or any they pick. */
export function AppIconScreen({ look }: { look: MascotLook }) {
  const styles = useStyles();
  const { changer, icon: current, isMatching } = useAppIconStore();
  const canChange = changer !== null;
  const shown = canChange
    ? APP_ICONS.find(({ id }) => id === current)
    : closestIcon(look);
  return (
    <SettingsScreen title="App icon" testID="app-icon-screen">
      <View style={styles.shown}>
        {shown ? (
          <Image source={shown.picture} style={styles.shownPicture} />
        ) : null}
        <Text testID="app-icon-name" style={styles.name}>
          {shown?.label}
        </Text>
        {canChange ? null : (
          <Text testID="app-icon-needs-update" style={styles.needsUpdate}>
            Changing the icon needs the next version of the app. This is the one
            closest to your GAIA.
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
          onChange={(isOn) => orSay(matchMyGaia(isOn, look))}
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
                onPick={() => orSay(pickIcon(icon.id))}
              />
            ))}
          </View>
        </View>
      ))}
    </SettingsScreen>
  );
}

const useStyles = themedStyles((colors) => ({
  shown: { alignItems: "center", gap: 12, paddingTop: 4 },
  shownPicture: {
    width: SHOWN_PT,
    height: SHOWN_PT,
    borderRadius: SHOWN_PT * CORNER,
    borderCurve: "continuous",
  },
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
  tile: { padding: 4 },
  pressed: { transform: [{ scale: 0.95 }] },
  ring: {
    flex: 1,
    padding: 4,
    borderRadius: 22,
    borderCurve: "continuous",
    borderWidth: 2,
    borderColor: "transparent",
  },
  ringPicked: { borderColor: colors.contrast },
  picture: { flex: 1 },
}));
