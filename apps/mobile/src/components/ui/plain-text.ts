import { parseMessage } from "@gaia/shared/markdown/parse";

/** Whether the content is running text, whose bubble can hug it; a list, table or code block needs the full width. */
export const isPlainText = (content: string): boolean =>
  parseMessage(content).children.every(
    ({ type }) => type === "paragraph" || type === "heading",
  );
