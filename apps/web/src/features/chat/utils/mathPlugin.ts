import "katex/dist/katex.min.css";
import { MESSAGE_MATH_PLUGIN } from "@shared/markdown/math";
import rehypeKatex from "rehype-katex";
import type { PluginConfig } from "streamdown";

/** Math in chat markdown, loaded by the first message that holds some. */
export const MATH_PLUGINS: PluginConfig = {
  math: {
    name: "katex",
    type: "math",
    remarkPlugin: MESSAGE_MATH_PLUGIN,
    rehypePlugin: rehypeKatex,
  },
};
