/** Reanimated with every move already over. */
import { type ComponentProps, type ReactNode, useRef, useState } from "react";
import * as ReactNative from "./react-native";

function createValue<T>(first: T) {
  let now = first;
  return {
    get: () => now,
    set: (next: T) => {
      now = next;
    },
  };
}

const arrive = (
  to: number,
  _config: unknown,
  onDone?: (d: boolean) => void,
) => {
  if (onDone) queueMicrotask(() => onDone(true));
  return to;
};

export const useSharedValue = <T,>(first: T) =>
  useState(() => createValue(first))[0];
export const useDerivedValue = <T,>(get: () => T) => ({ get });
export const useAnimatedStyle = () => ({});
export const useFrameCallback = () => undefined;
export const measure = () => null;
export const useAnimatedReaction = () => undefined;
export const useAnimatedRef = () => useRef(null);
export const SensorType = { GRAVITY: 3 };
/** A phone that feels nothing. */
export const useAnimatedSensor = () => ({
  sensor: useSharedValue({ x: 0, y: 0, z: 0 }),
});
export const useScrollOffset = () => useSharedValue(0);
export const useReducedMotion = () => false;
export const withSpring = arrive;
export const withTiming = arrive;
export const withDelay = (_ms: number, to: number) => to;
export const withRepeat = (to: number) => to;
export const withSequence = (...to: number[]) => to.at(-1);
export const cancelAnimation = () => undefined;
export const scrollTo = () => undefined;
export const interpolate = () => 1;
export const interpolateColor = () => "#000000";
/** How a thing enters is never seen here. */
export const FadeIn = undefined;
export const FadeInDown = undefined;
export const Easing = {
  bezier: () => undefined,
  inOut: () => undefined,
  sin: undefined,
  linear: undefined,
};
export const LayoutAnimationConfig = ({ children }: { children: ReactNode }) =>
  children;
/** An animated view is never flattened away. */
const AnimatedView = (props: ComponentProps<typeof ReactNative.View>) => (
  <ReactNative.View {...props} collapsable={false} />
);
export default {
  View: AnimatedView,
  ScrollView: ReactNative.ScrollView,
  Text: ReactNative.Text,
  createAnimatedComponent: <T,>(component: T) => component,
};
