import { useThemeName } from "@/ui/theme";

const HEX = /^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i;
/** How much of the picked colour is left once light has deepened it. */
const KEPT = 0.6;

const deepened = (color: string) => {
  const channels = HEX.exec(color)?.slice(1);
  if (!channels) return color;
  return `rgb(${channels.map((hex) => Math.round(Number.parseInt(hex, 16) * KEPT)).join(", ")})`;
};
const asPicked = (color: string) => color;

/** Turns a colour somebody picked into one for words: light deepens it, as web's does. */
export const usePickedInk = () =>
  useThemeName() === "light" ? deepened : asPicked;
