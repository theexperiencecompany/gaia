import { formatJsonLikeString, normalizeValue } from "@gaia/shared/utils";
import { Text } from "./elements";
import { Markdown } from "./markdown";
import { ScrollShadow } from "./scroll-shadow";

/** A tool's input or output: data laid out as JSON, anything else as small markdown. */
export function CompactMarkdown({ content }: { content: unknown }) {
  const { data, isStructured } = normalizeValue(content);
  return (
    <ScrollShadow className="max-h-60 w-full rounded-xl bg-zinc-900/50 p-3">
      {isStructured ? (
        <Text className="font-mono text-xs text-zinc-400">
          {typeof data === "string"
            ? formatJsonLikeString(data)
            : JSON.stringify(data, null, 2)}
        </Text>
      ) : (
        <Markdown content={String(data)} className="text-xs text-zinc-400" />
      )}
    </ScrollShadow>
  );
}
