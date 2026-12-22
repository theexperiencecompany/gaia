import { Image } from "expo-image";
import * as Linking from "expo-linking";
import { memo, type ReactNode } from "react";
import { Text as RNText, ScrollView, type TextStyle, View } from "react-native";
import {
  type Block,
  blockKey,
  decodeEntities,
  type InlineSegment,
  type ListItem,
  listItemKey,
  parseBlocks,
  repairStreamingMarkdown,
  segmentKey,
} from "@/components/ui/markdown-parser";
import { CodeBlock } from "@/features/chat/components/code-block/CodeBlock";

const COLORS = {
  text: "#f1f4fa",
  muted: "#9aa4b8",
  blockquoteBorder: "rgba(0,187,255,0.45)",
  hr: "rgba(255,255,255,0.10)",
  link: "#38c6ff",
  codeBg: "rgba(255,255,255,0.08)",
} as const;

const FONT = {
  regular: "Inter_400Regular",
  medium: "Inter_500Medium",
  semibold: "Inter_600SemiBold",
  bold: "Inter_700Bold",
  mono: "AnonymousPro_400Regular",
} as const;

export interface MarkdownRendererProps {
  content: string;
  isStreaming?: boolean;
  /** Body text color; defaults to the chat foreground. */
  color?: string;
  fontSize?: number;
}

function InlineText({
  segments,
  baseStyle,
}: {
  segments: readonly InlineSegment[];
  baseStyle: TextStyle;
}) {
  return (
    <RNText style={baseStyle} selectable>
      {segments.map((segment, index) => {
        const key = segmentKey(segment, index);
        switch (segment.type) {
          case "text":
            return <RNText key={key}>{decodeEntities(segment.text)}</RNText>;
          case "bold":
            return (
              <RNText key={key} style={{ fontFamily: FONT.semibold }}>
                {decodeEntities(segment.text)}
              </RNText>
            );
          case "italic":
            return (
              <RNText key={key} style={{ fontStyle: "italic" }}>
                {decodeEntities(segment.text)}
              </RNText>
            );
          case "boldItalic":
            return (
              <RNText
                key={key}
                style={{ fontFamily: FONT.semibold, fontStyle: "italic" }}
              >
                {decodeEntities(segment.text)}
              </RNText>
            );
          case "strikethrough":
            return (
              <RNText key={key} style={{ textDecorationLine: "line-through" }}>
                {decodeEntities(segment.text)}
              </RNText>
            );
          case "code":
            return (
              <RNText
                key={key}
                style={{ fontFamily: FONT.mono, color: "#dbe7ff" }}
              >
                {" "}
                {segment.text}{" "}
              </RNText>
            );
          case "mathInline":
            return (
              <RNText
                key={key}
                style={{ fontFamily: FONT.mono, color: "#cfe6ff" }}
              >
                {segment.text}
              </RNText>
            );
          case "link":
            return (
              <RNText
                key={key}
                style={{ color: COLORS.link, textDecorationLine: "underline" }}
                onPress={() => {
                  if (segment.url) void Linking.openURL(segment.url);
                }}
              >
                {decodeEntities(segment.text)}
              </RNText>
            );
          case "image":
            return (
              <RNText
                key={key}
                style={{ color: COLORS.link, textDecorationLine: "underline" }}
                onPress={() => {
                  if (segment.url) void Linking.openURL(segment.url);
                }}
              >
                {segment.alt || "image"}
              </RNText>
            );
          default:
            return null;
        }
      })}
    </RNText>
  );
}

function TableBlock({ block }: { block: Extract<Block, { type: "table" }> }) {
  return (
    <ScrollView
      horizontal
      showsHorizontalScrollIndicator={false}
      style={{ marginVertical: 6 }}
    >
      <View
        style={{
          borderWidth: 1,
          borderColor: COLORS.hr,
          borderRadius: 12,
          overflow: "hidden",
        }}
      >
        {block.rows.map((row, rowIndex) => (
          <View key={rowIndex} style={{ flexDirection: "row" }}>
            {row.map((cell, cellIndex) => (
              <View
                key={cellIndex}
                style={{
                  minWidth: 104,
                  maxWidth: 220,
                  paddingHorizontal: 10,
                  paddingVertical: 7,
                  backgroundColor:
                    rowIndex === 0 ? "rgba(255,255,255,0.06)" : "transparent",
                  borderBottomWidth: rowIndex === block.rows.length - 1 ? 0 : 1,
                  borderBottomColor: COLORS.hr,
                }}
              >
                <RNText
                  style={{
                    color: COLORS.text,
                    fontSize: 13,
                    fontFamily: rowIndex === 0 ? FONT.semibold : FONT.regular,
                    textAlign: block.alignments[cellIndex] ?? "left",
                  }}
                >
                  {decodeEntities(cell)}
                </RNText>
              </View>
            ))}
          </View>
        ))}
      </View>
    </ScrollView>
  );
}

function ListItems({
  items,
  ordered,
  start,
  textStyle,
}: {
  items: readonly ListItem[];
  ordered: boolean;
  start: number;
  textStyle: TextStyle;
}) {
  return (
    <View style={{ gap: 4 }}>
      {items.map((item, index) => (
        <View
          key={listItemKey(item, index)}
          style={{ flexDirection: "row", alignItems: "flex-start" }}
        >
          <RNText
            style={{
              ...textStyle,
              width: 22,
              color: COLORS.muted,
              fontFamily: FONT.medium,
            }}
          >
            {item.task
              ? item.checked
                ? "☑"
                : "☐"
              : ordered
                ? `${start + index}.`
                : "•"}
          </RNText>
          <View style={{ flex: 1 }}>
            {item.blocks.map((child, childIndex) => (
              <BlockView
                key={blockKey(child, childIndex)}
                block={child}
                textStyle={textStyle}
              />
            ))}
          </View>
        </View>
      ))}
    </View>
  );
}

function BlockView({
  block,
  textStyle,
}: {
  block: Block;
  textStyle: TextStyle;
}) {
  switch (block.type) {
    case "paragraph": {
      const visible = block.segments.filter(
        (s) => s.type !== "text" || s.text.trim().length > 0,
      );
      if (visible.length === 0) return null;
      if (visible.length === 1 && visible[0].type === "image") {
        const image = visible[0];
        return (
          <Image
            source={{ uri: image.url }}
            contentFit="cover"
            style={{
              width: "100%",
              height: 190,
              borderRadius: 14,
              marginVertical: 6,
              backgroundColor: "rgba(255,255,255,0.05)",
            }}
          />
        );
      }
      return <InlineText segments={block.segments} baseStyle={textStyle} />;
    }
    case "heading": {
      const size =
        block.level <= 1
          ? 25
          : block.level === 2
            ? 21
            : block.level === 3
              ? 19
              : 17;
      return (
        <RNText
          style={{
            color: COLORS.text,
            fontFamily: FONT.semibold,
            fontSize: size,
            lineHeight: Math.round(size * 1.3),
            marginTop: 6,
            marginBottom: 2,
          }}
        >
          {block.segments.map((segment, index) => (
            <InlineText
              key={segmentKey(segment, index)}
              segments={[segment]}
              baseStyle={{
                color: COLORS.text,
                fontFamily: FONT.semibold,
                fontSize: size,
                lineHeight: Math.round(size * 1.3),
              }}
            />
          ))}
        </RNText>
      );
    }
    case "codeBlock":
      return <CodeBlock language={block.language} code={block.code} />;
    case "mathBlock":
      return (
        <View
          style={{
            backgroundColor: "rgba(255,255,255,0.05)",
            borderRadius: 12,
            padding: 12,
            marginVertical: 6,
          }}
        >
          <RNText
            style={{ color: "#cfe6ff", fontFamily: FONT.mono, fontSize: 14 }}
          >
            {block.code}
          </RNText>
        </View>
      );
    case "blockquote":
      return (
        <View
          style={{
            borderLeftWidth: 3,
            borderLeftColor: COLORS.blockquoteBorder,
            paddingLeft: 12,
            marginVertical: 4,
          }}
        >
          <InlineText
            segments={block.segments}
            baseStyle={{ ...textStyle, color: COLORS.muted }}
          />
        </View>
      );
    case "list":
      return (
        <ListItems
          items={block.items}
          ordered={block.ordered}
          start={block.start}
          textStyle={textStyle}
        />
      );
    case "table":
      return <TableBlock block={block} />;
    case "hr":
      return (
        <View
          style={{
            height: 1,
            backgroundColor: COLORS.hr,
            marginVertical: 12,
          }}
        />
      );
    default:
      return null;
  }
}

function MarkdownRendererInner({
  content,
  isStreaming = false,
  color,
  fontSize = 16,
}: MarkdownRendererProps) {
  if (!content.trim()) return null;
  const source = isStreaming ? repairStreamingMarkdown(content) : content;
  const blocks = parseBlocks(source.split("\n"));
  const textStyle: TextStyle = {
    color: color ?? COLORS.text,
    fontFamily: FONT.regular,
    fontSize,
    lineHeight: Math.round(fontSize * 1.55),
  };
  return (
    <View style={{ gap: 8 }}>
      {blocks.map((block, index) => (
        <BlockView
          key={blockKey(block, index)}
          block={block}
          textStyle={textStyle}
        />
      ))}
    </View>
  );
}

/** Whether the content is running text, whose bubble can hug it; a list, table or code block needs the full width. */
export const isPlainText = (content: string): boolean =>
  parseBlocks(content.split("\n")).every(
    ({ type }) => type === "paragraph" || type === "heading",
  );

const MarkdownRenderer = memo(MarkdownRendererInner);

export type { ReactNode };
export { MarkdownRenderer };
