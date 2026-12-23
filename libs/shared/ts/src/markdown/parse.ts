import type { Root } from "mdast";
import remarkInlineLinks from "remark-inline-links";
import remarkParse from "remark-parse";
import remend from "remend";
import { unified } from "unified";
import { MESSAGE_MATH_PLUGIN } from "./math";
import { MESSAGE_REMARK_PLUGINS } from "./plugins";

const processor = unified()
  .use(remarkParse)
  .use([MESSAGE_MATH_PLUGIN])
  .use(MESSAGE_REMARK_PLUGINS)
  .use(remarkInlineLinks)
  .freeze();

/**
 * A message as a markdown tree, for a client that draws it natively. While it is
 * still arriving, half-written marks are closed as the web's renderer closes them.
 */
export function parseMessage(content: string, isStreaming = false): Root {
  const source = isStreaming ? remend(content) : content;
  return processor.runSync(processor.parse(source), source) as Root;
}
