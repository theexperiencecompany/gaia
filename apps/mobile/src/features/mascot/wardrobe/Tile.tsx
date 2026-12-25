import type { ReactNode } from "react";
import { type GestureResponderEvent, Pressable } from "react-native";
import { useSafeAreaFrame } from "react-native-safe-area-context";
import { haptics } from "@/ui/haptics";
import { themedStyles } from "@/ui/theme";

export type Touch = Pick<
  GestureResponderEvent["nativeEvent"],
  "pageX" | "pageY"
>;

const COLUMNS = 4;
/** Beside the tiles, to the edge of the screen. */
export const PAGE_SIDE = 14;

interface TileProps {
  label: string;
  isPicked: boolean;
  onPick: (touch: Touch) => void;
  children: ReactNode;
  testID?: string;
}

/** One thing to pick: a small GAIA with it on. */
export function Tile({ label, isPicked, onPick, children, testID }: TileProps) {
  const styles = useStyles();
  // In points: a share of the row with a fixed shape is laid out too low, and what is in it off its middle.
  const side = (useSafeAreaFrame().width - 2 * PAGE_SIDE) / COLUMNS;
  return (
    <Pressable
      testID={testID}
      accessibilityRole="button"
      accessibilityLabel={label}
      accessibilityState={{ selected: isPicked }}
      onPress={({ nativeEvent }) => {
        haptics.selection();
        onPick(nativeEvent);
      }}
      style={({ pressed }) => [
        styles.tile,
        { width: side, height: side },
        isPicked && styles.picked,
        pressed && styles.pressed,
      ]}
    >
      {children}
    </Pressable>
  );
}

const useStyles = themedStyles((colors) => ({
  tile: {
    alignItems: "center",
    justifyContent: "center",
    borderRadius: 26,
    borderCurve: "continuous",
  },
  picked: { backgroundColor: colors.control },
  pressed: { transform: [{ scale: 0.9 }] },
}));
