import { getImageProps } from "next/image";
import {
  BRIEF_LETTER_MAX_WIDTH_PX,
  BRIEF_LETTER_WIDTH,
} from "@/features/briefing/letterTokens";
import type { Letter } from "@/features/landing/components/home/traits/letters";

/** The whole letter as the reader asks for it, for loading it before it is opened. */
export function letterImage({ name, src, width, height }: Letter) {
  return getImageProps({
    src,
    alt: `A morning letter in the ${name} design`,
    width: BRIEF_LETTER_MAX_WIDTH_PX,
    height: Math.round((BRIEF_LETTER_MAX_WIDTH_PX * height) / width),
    sizes: BRIEF_LETTER_WIDTH,
    loading: "eager",
  });
}
