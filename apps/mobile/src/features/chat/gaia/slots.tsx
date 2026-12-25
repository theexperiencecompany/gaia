import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
} from "react";
import type { StyleProp, View, ViewStyle } from "react-native";
import Animated, {
  type AnimatedRef,
  useAnimatedRef,
} from "react-native-reanimated";

/** Every place GAIA can be in the chat, with how wide its ball is there. */
export const SLOT_SIZES = {
  ask: 92,
  work: 46,
  hero: 132,
  writing: 150,
  steps: 104,
  header: 48,
} as const;

export type SlotName = keyof typeof SLOT_SIZES;

/** The first of these that is on screen is where GAIA goes. */
const FIRST_TO_LAST = Object.keys(SLOT_SIZES) as SlotName[];

export interface Slot {
  name: SlotName;
  view: AnimatedRef<View>;
}

type Open = (slot: Slot) => () => void;

const SlotsContext = createContext<Open | null>(null);
export const SlotsProvider = SlotsContext.Provider;

/** The places on screen now, and the one GAIA belongs in. */
export function useSlots(): { open: Open; slot: Slot | undefined } {
  const [slots, setSlots] = useState<readonly Slot[]>([]);
  const open = useCallback<Open>((slot) => {
    setSlots((current) => [...current, slot]);
    return () => setSlots((current) => current.filter((one) => one !== slot));
  }, []);
  // The newest of a name wins, for a line that moves from one row of the thread to the next.
  const name = FIRST_TO_LAST.find((one) =>
    slots.some((slot) => slot.name === one),
  );
  return { open, slot: slots.filter((slot) => slot.name === name).at(-1) };
}

interface GaiaSlotProps {
  name: SlotName;
  style?: StyleProp<ViewStyle>;
}

/** Room for GAIA. The chat has one GAIA, which comes here while this is on screen. */
export function GaiaSlot({ name, style }: GaiaSlotProps) {
  const open = useContext(SlotsContext);
  if (!open) throw new Error("A place for GAIA belongs in ChatStage");
  const view = useAnimatedRef<View>();
  const close = useRef<(() => void) | undefined>(undefined);
  useEffect(() => () => close.current?.(), []);
  const size = SLOT_SIZES[name];
  return (
    <Animated.View
      ref={view}
      collapsable={false}
      pointerEvents="none"
      testID={`gaia-slot-${name}`}
      // Only once it has a place can GAIA be told to go there.
      onLayout={() => {
        if (!close.current) close.current = open({ name, view });
      }}
      style={[{ width: size, height: size }, style]}
    />
  );
}
