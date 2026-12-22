import remarkBreaks from "remark-breaks";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import remarkSmartypants from "remark-smartypants";
import remarkSupersub from "remark-supersub";
import type { Pluggable, PluggableList } from "unified";
import { remarkBareListMarker } from "./remarkBareListMarker";

/** How a message is read everywhere: GFM, a line break per newline, smart punctuation, super- and subscript. */
export const MESSAGE_REMARK_PLUGINS: PluggableList = [
  remarkGfm,
  remarkBreaks,
  remarkSmartypants,
  remarkSupersub,
  remarkBareListMarker,
];

/** Only $$…$$ is math: a single $ is currency ("$347.53 … $8"), which remark-math reads as a formula. */
export const MESSAGE_MATH_PLUGIN: Extract<Pluggable, unknown[]> = [
  remarkMath,
  { singleDollarTextMath: false },
];
