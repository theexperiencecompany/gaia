import type { PhrasingContent } from "mdast";
import { Linking, Text } from "react-native";
import { webUrl } from "@/lib/constants";
import { fonts, themedStyles } from "@/ui/theme";

const OPENABLE = /^(https?|mailto|tel):/i;
const LINE_BREAK_TAG = /^<br\s*\/?>$/i;

/** Opens what a message links to: a page, an address or a number, never another app's scheme. */
function openLink(url: string) {
  const target = url.startsWith("/") ? webUrl(url) : url;
  if (OPENABLE.test(target)) void Linking.openURL(target);
}

const useInlineStyles = themedStyles((colors) => ({
  link: { color: colors.accentText, fontFamily: fonts.medium },
  code: { color: colors.code, fontFamily: fonts.mono },
}));

interface InlineProps {
  nodes: readonly PhrasingContent[];
  fontSize: number;
}

/** Running text inside a Text: marks nest, so a link in bold is both. */
export function Inline({ nodes, fontSize }: InlineProps) {
  return nodes.map((node) => (
    <InlineNode
      key={node.position?.start.offset ?? node.type}
      node={node}
      fontSize={fontSize}
    />
  ));
}

function InlineNode({
  node,
  fontSize,
}: {
  node: PhrasingContent;
  fontSize: number;
}) {
  const styles = useInlineStyles();
  switch (node.type) {
    case "text":
      return node.value;
    case "break":
      return "\n";
    case "html":
      return LINE_BREAK_TAG.test(node.value) ? "\n" : null;
    case "strong":
      return (
        <Text style={{ fontFamily: fonts.semibold }}>
          <Inline nodes={node.children} fontSize={fontSize} />
        </Text>
      );
    case "emphasis":
      return (
        <Text style={{ fontStyle: "italic" }}>
          <Inline nodes={node.children} fontSize={fontSize} />
        </Text>
      );
    case "delete":
      return (
        <Text style={{ textDecorationLine: "line-through" }}>
          <Inline nodes={node.children} fontSize={fontSize} />
        </Text>
      );
    case "inlineCode":
    case "inlineMath":
      return <Text style={styles.code}>{node.value}</Text>;
    case "link":
      return (
        <Text
          accessibilityRole="link"
          style={styles.link}
          onPress={() => openLink(node.url)}
        >
          <Inline nodes={node.children} fontSize={fontSize} />
        </Text>
      );
    case "image":
      return (
        <Text
          accessibilityRole="link"
          style={styles.link}
          onPress={() => openLink(node.url)}
        >
          {node.alt || "image"}
        </Text>
      );
    default:
      // Super- and subscript are the plugin's own nodes, which mdast has no type for.
      return "children" in node ? (
        <Text style={{ fontSize: fontSize * 0.75 }}>
          <Inline
            nodes={node.children as PhrasingContent[]}
            fontSize={fontSize}
          />
        </Text>
      ) : null;
  }
}
