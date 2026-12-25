import { parseMessage } from "@gaia/shared/markdown/parse";
import { Image } from "expo-image";
import { useRouter } from "expo-router";
import type { List, ListItem, Paragraph, RootContent, Table } from "mdast";
import {
  Pressable,
  ScrollView,
  Text,
  type TextStyle,
  View,
} from "react-native";
import { Tick02Icon } from "@/components/icons";
import { CodeBlock } from "@/features/chat/components/code-block/CodeBlock";
import { fileSource } from "@/lib/api";
import { fonts, themedStyles, useColors } from "@/ui/theme";
import { Inline } from "./markdown-inline";

const DEFAULT_SIZE = 16;
const HEADING_SIZES = [25, 21, 19, 17, 17, 17] as const;

interface MarkdownRendererProps {
  content: string;
  isStreaming?: boolean;
  /** Body text color; defaults to the chat foreground. */
  color?: string;
  fontSize?: number;
}

type BodyStyle = TextStyle & { fontSize: number };

interface BlockProps<Node> {
  node: Node;
  textStyle: BodyStyle;
}

const nodeKey = ({ type, position }: RootContent | ListItem) =>
  `${type}-${position?.start.offset}`;

function Picture({ url, alt }: { url: string; alt?: string | null }) {
  const styles = useStyles();
  const router = useRouter();
  return (
    <Pressable
      accessibilityRole="imagebutton"
      accessibilityLabel={alt || "Image"}
      onPress={() => router.push({ pathname: "/image", params: { url } })}
    >
      <Image
        source={fileSource(url)}
        contentFit="cover"
        style={styles.picture}
      />
    </Pressable>
  );
}

function ParagraphBlock({ node, textStyle }: BlockProps<Paragraph>) {
  const [only, ...rest] = node.children;
  if (only?.type === "image" && rest.length === 0)
    return <Picture url={only.url} alt={only.alt} />;
  return (
    <Text style={textStyle} selectable>
      <Inline nodes={node.children} fontSize={textStyle.fontSize} />
    </Text>
  );
}

function TableBlock({ node }: { node: Table }) {
  const styles = useStyles();
  return (
    <ScrollView
      horizontal
      showsHorizontalScrollIndicator={false}
      style={styles.tableScroll}
    >
      <View style={styles.table}>
        {node.children.map((row, rowIndex) => (
          <View key={row.position?.start.offset} style={styles.tableRow}>
            {row.children.map((cell, column) => (
              <View
                key={cell.position?.start.offset}
                style={[
                  styles.cell,
                  rowIndex === 0 && styles.headCell,
                  rowIndex < node.children.length - 1 && styles.cellDivider,
                ]}
              >
                <Text
                  style={[
                    styles.cellText,
                    rowIndex === 0 && { fontFamily: fonts.semibold },
                    { textAlign: node.align?.[column] ?? "left" },
                  ]}
                >
                  <Inline
                    nodes={cell.children}
                    fontSize={styles.cellText.fontSize}
                  />
                </Text>
              </View>
            ))}
          </View>
        ))}
      </View>
    </ScrollView>
  );
}

function ListMarker({
  list,
  item,
  index,
  textStyle,
}: {
  list: List;
  item: ListItem;
  index: number;
  textStyle: BodyStyle;
}) {
  const styles = useStyles();
  if (typeof item.checked === "boolean")
    return (
      <View style={[styles.marker, { height: textStyle.lineHeight }]}>
        <View style={[styles.checkbox, item.checked && styles.checked]}>
          {item.checked && (
            <Tick02Icon size={11} className="text-accent-foreground" />
          )}
        </View>
      </View>
    );
  if (list.ordered)
    return (
      <Text style={[textStyle, styles.number]}>
        {`${(list.start ?? 1) + index}.`}
      </Text>
    );
  return (
    <View style={[styles.marker, { height: textStyle.lineHeight }]}>
      <View style={styles.bullet} />
    </View>
  );
}

function ListBlock({ node, textStyle }: BlockProps<List>) {
  const styles = useStyles();
  return (
    <View style={styles.list}>
      {node.children.map((item, index) => (
        <View key={nodeKey(item)} style={styles.item}>
          <ListMarker
            list={node}
            item={item}
            index={index}
            textStyle={textStyle}
          />
          <View style={styles.itemBody}>
            {item.children.map((child) => (
              <Block key={nodeKey(child)} node={child} textStyle={textStyle} />
            ))}
          </View>
        </View>
      ))}
    </View>
  );
}

function Block({ node, textStyle }: BlockProps<RootContent>) {
  const colors = useColors();
  const styles = useStyles();
  switch (node.type) {
    case "paragraph":
      return <ParagraphBlock node={node} textStyle={textStyle} />;
    case "heading": {
      const fontSize = HEADING_SIZES[node.depth - 1];
      return (
        <Text
          selectable
          style={[
            styles.heading,
            { fontSize, lineHeight: Math.round(fontSize * 1.3) },
          ]}
        >
          <Inline nodes={node.children} fontSize={fontSize} />
        </Text>
      );
    }
    case "code":
      return <CodeBlock language={node.lang ?? ""} code={node.value} />;
    case "math":
      return (
        <View style={styles.math}>
          <Text style={styles.mathText}>{node.value}</Text>
        </View>
      );
    case "blockquote":
      return (
        <View style={styles.quote}>
          {node.children.map((child) => (
            <Block
              key={nodeKey(child)}
              node={child}
              textStyle={{ ...textStyle, color: colors.textSecondary }}
            />
          ))}
        </View>
      );
    case "list":
      return <ListBlock node={node} textStyle={textStyle} />;
    case "table":
      return <TableBlock node={node} />;
    case "thematicBreak":
      return <View style={styles.rule} />;
    default:
      return null;
  }
}

/** A message's markdown, read by the same rules as on the web and drawn natively. */
export function MarkdownRenderer({
  content,
  isStreaming = false,
  color,
  fontSize = DEFAULT_SIZE,
}: MarkdownRendererProps) {
  const colors = useColors();
  const styles = useStyles();
  const { children } = parseMessage(content, isStreaming);
  if (children.length === 0) return null;
  const textStyle = {
    color: color ?? colors.text,
    fontFamily: fonts.regular,
    fontSize,
    lineHeight: Math.round(fontSize * 1.55),
  };
  return (
    <View style={styles.root}>
      {children.map((node) => (
        <Block key={nodeKey(node)} node={node} textStyle={textStyle} />
      ))}
    </View>
  );
}

const useStyles = themedStyles((colors) => ({
  root: { gap: 8 },
  picture: {
    width: "100%",
    height: 190,
    borderRadius: 14,
    marginVertical: 6,
    backgroundColor: colors.surface,
  },
  heading: {
    color: colors.text,
    fontFamily: fonts.semibold,
    marginTop: 6,
    marginBottom: 2,
  },
  tableScroll: { marginVertical: 6 },
  table: {
    borderWidth: 1,
    borderColor: colors.hairline,
    borderRadius: 12,
    overflow: "hidden",
  },
  tableRow: { flexDirection: "row" },
  // One width for every cell, so the columns line up from row to row.
  cell: { width: 150, paddingHorizontal: 10, paddingVertical: 7 },
  headCell: { backgroundColor: colors.surface },
  cellDivider: { borderBottomWidth: 1, borderBottomColor: colors.hairline },
  cellText: { color: colors.text, fontFamily: fonts.regular, fontSize: 13 },
  list: { gap: 4 },
  item: { flexDirection: "row", alignItems: "flex-start" },
  itemBody: { flex: 1, gap: 4 },
  marker: { width: 22, justifyContent: "center" },
  number: { width: 26, color: colors.textSecondary, fontFamily: fonts.medium },
  bullet: {
    width: 5,
    height: 5,
    borderRadius: 2.5,
    marginLeft: 4,
    backgroundColor: colors.textSecondary,
  },
  checkbox: {
    width: 15,
    height: 15,
    borderRadius: 4,
    borderWidth: 1.5,
    borderColor: colors.textMuted,
    alignItems: "center",
    justifyContent: "center",
  },
  checked: { backgroundColor: colors.accent, borderColor: colors.accent },
  math: {
    backgroundColor: colors.surface,
    borderRadius: 12,
    padding: 12,
    marginVertical: 6,
  },
  mathText: { color: colors.code, fontFamily: fonts.mono, fontSize: 14 },
  quote: {
    borderLeftWidth: 3,
    borderLeftColor: colors.accentBorder,
    paddingLeft: 12,
    marginVertical: 4,
    gap: 8,
  },
  rule: { height: 1, backgroundColor: colors.hairline, marginVertical: 12 },
}));
