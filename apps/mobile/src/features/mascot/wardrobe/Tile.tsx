import type { ReactNode } from "react";
import { type GestureResponderEvent, Pressable } from "react-native";
import { haptics } from "@/ui/haptics";
import { themedStyles } from "@/ui/theme";

export type Touch = Pick<
  GestureResponderEvent["nativeEvent"],
  "pageX" | "pageY"
>;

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
    width: "25%",
    aspectRatio: 1,
    alignItems: "center",
    justifyContent: "center",
    borderRadius: 26,
    borderCurve: "continuous",
  },
  picked: { backgroundColor: colors.control },
  pressed: { transform: [{ scale: 0.9 }] },
}));
