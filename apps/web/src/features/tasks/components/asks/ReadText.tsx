import type { Components } from "streamdown";

import MarkdownRenderer from "@/features/chat/components/interface/MarkdownRenderer";
import { RichContentRenderer } from "@/features/chat/components/interface/RichContentRenderer";

/** A table inside a card: rows on hairlines, with no box of its own around them. */
const FLAT_TABLE: Components = {
  table: ({ children }) => (
    <div className="my-3 overflow-x-auto first:mt-0 last:mb-0">
      <table className="w-full border-collapse text-left tabular-nums">
        {children}
      </table>
    </div>
  ),
  thead: ({ children }) => <thead>{children}</thead>,
  tbody: ({ children }) => (
    <tbody className="[&>tr:last-child]:border-b-0">{children}</tbody>
  ),
  tr: ({ children }) => (
    <tr className="border-b border-line-strong">{children}</tr>
  ),
  th: ({ children }) => (
    <th className="pr-4 pb-2 text-sm font-normal text-ink-muted last:pr-0">
      {children}
    </th>
  ),
  td: ({ children }) => (
    <td className="py-2.5 pr-4 align-top text-ink-body first:font-medium first:text-ink last:pr-0">
      {children}
    </td>
  ),
};

/** What GAIA wrote to be read, on a card of its own. */
export function ReadText({ content }: { content: string }) {
  return (
    <RichContentRenderer
      content={content}
      renderMarkdown={(segment) => (
        <MarkdownRenderer
          key={segment.offset}
          content={segment.content}
          components={FLAT_TABLE}
        />
      )}
    />
  );
}
