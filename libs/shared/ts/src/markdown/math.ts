import remarkMath from "remark-math";
import type { Pluggable } from "unified";

/**
 * Only $$…$$ is math: a single $ is currency ("$347.53 … $8"), which remark-math reads as a formula.
 * Apart from the other plugins, so the web loads it only for a message that holds a formula.
 */
export const MESSAGE_MATH_PLUGIN: Extract<Pluggable, unknown[]> = [
  remarkMath,
  { singleDollarTextMath: false },
];
