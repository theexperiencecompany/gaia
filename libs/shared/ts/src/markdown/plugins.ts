import remarkBreaks from "remark-breaks";
import remarkGfm from "remark-gfm";
import remarkSmartypants from "remark-smartypants";
import remarkSupersub from "remark-supersub";
import type { PluggableList } from "unified";
import { remarkBareListMarker } from "./remarkBareListMarker";

/** How a message is read everywhere: GFM, a line break per newline, smart punctuation, super- and subscript. */
export const MESSAGE_REMARK_PLUGINS: PluggableList = [
  remarkGfm,
  remarkBreaks,
  remarkSmartypants,
  remarkSupersub,
  remarkBareListMarker,
];
