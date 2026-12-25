import type { Mascot } from "@gaia/shared/api/generated";
import { useMemo, useState } from "react";
import { View } from "react-native";
import { useReducedMotion } from "react-native-reanimated";
import {
  useSafeAreaFrame,
  useSafeAreaInsets,
} from "react-native-safe-area-context";
import { themedStyles } from "@/ui/theme";
import { PlacedGaia } from "../components/PlacedGaia";
import { useActing } from "../hooks/useActing";
import { DRAWN_HEIGHT, WARDROBE } from "./layout";
import { Wardrobe } from "./Wardrobe";

const TRAVEL = { mass: 1, stiffness: 260, damping: 33 };

interface WardrobeScreenProps {
  mascot: Mascot;
  onDone: (mascot: Mascot) => void;
  onClose: () => void;
}

/** The wardrobe as a page of its own, with the GAIA that wears it all. */
export function WardrobeScreen({
  mascot,
  onDone,
  onClose,
}: WardrobeScreenProps) {
  const styles = useStyles();
  const { width, height } = useSafeAreaFrame();
  const { top } = useSafeAreaInsets();
  const isStill = useReducedMotion();
  const [draft, setDraft] = useState(mascot);
  const scale = Math.min(1, height / DRAWN_HEIGHT);
  const place = useMemo(
    () => ({
      x: width / 2,
      y: top + WARDROBE.y * scale,
      size: WARDROBE.size * scale,
    }),
    [width, top, scale],
  );
  const { actor, react } = useActing(place);
  return (
    <View testID="wardrobe-screen" style={styles.screen}>
      <Wardrobe
        mascot={draft}
        onChange={setDraft}
        react={react}
        nameTop={top + WARDROBE.title * scale}
        sheetTop={top + WARDROBE.sheet * scale}
        onClose={onClose}
        onDone={() => onDone({ ...draft, name: draft.name.trim() })}
      />
      <PlacedGaia
        look={draft}
        actor={actor}
        place={place}
        travel={isStill ? { duration: 0 } : TRAVEL}
      />
    </View>
  );
}

const useStyles = themedStyles((colors) => ({
  screen: { flex: 1, backgroundColor: colors.bg },
}));
