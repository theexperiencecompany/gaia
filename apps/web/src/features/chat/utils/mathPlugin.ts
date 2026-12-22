import "katex/dist/katex.min.css";
import rehypeKatex from "rehype-katex";
import remarkMath from "remark-math";
import type { PluginConfig } from "streamdown";

/**
 * Math in chat markdown, loaded by the first message that holds some. Only `$$…$$` is math: a single
 * `$` is currency ("$347.53 … $8"), which remark-math's default renders as a formula.
 */
export const MATH_PLUGINS: PluginConfig = {
  math: {
    name: "katex",
    type: "math",
    remarkPlugin: [remarkMath, { singleDollarTextMath: false }],
    rehypePlugin: rehypeKatex,
  },
};
