import { nativeClasses } from "@gaia/shared/cards/native-classes";
import {
  Children,
  cloneElement,
  Fragment,
  isValidElement,
  type ReactElement,
  type ReactNode,
} from "react";
import {
  Text as RNText,
  type StyleProp,
  StyleSheet,
  type TextStyle,
  View,
  type ViewStyle,
} from "react-native";
import { ScopedTheme } from "uniwind";
import { cn } from "@/lib/utils";
import { InheritedTextStyle, useInheritedTextStyle } from "./text-style";

const FONT_BY_WEIGHT: Record<string, string> = {
  "font-medium": "Inter_500Medium",
  "font-semibold": "Inter_600SemiBold",
  "font-bold": "Inter_700Bold",
  "font-mono": "AnonymousPro_400Regular",
};

function fontFamily(classes: string): string {
  const weight = classes
    .split(" ")
    .filter((name) => name in FONT_BY_WEIGHT || name === "font-normal")
    .at(-1);
  return FONT_BY_WEIGHT[weight ?? ""] ?? "Inter_400Regular";
}

interface TextProps {
  className?: string;
  style?: StyleProp<TextStyle>;
  children?: ReactNode;
}

/** Text in the styles of its box, as web text is; its own classes win. */
export function Text({ className, style, children }: TextProps) {
  // iOS paints filtered text as a solid block.
  const { filter: _filter, ...textStyle } = StyleSheet.flatten(style) ?? {};
  const { box, text, lines } = nativeClasses(className);
  const classes = cn(useInheritedTextStyle(), text);
  return (
    <InheritedTextStyle.Provider value={classes}>
      <RNText
        className={cn("shrink text-base text-ink", classes, box)}
        style={[{ fontFamily: fontFamily(classes) }, textStyle]}
        numberOfLines={lines}
      >
        {children}
      </RNText>
    </InheritedTextStyle.Provider>
  );
}

function isTextRun(child: ReactNode): child is string | number {
  return typeof child === "string" || typeof child === "number";
}

/** The children in order, with fragments opened so the text inside them is seen. */
function flatChildren(children: ReactNode): ReactNode[] {
  return Children.toArray(children).flatMap((child) =>
    isValidElement<{ children?: ReactNode }>(child) && child.type === Fragment
      ? flatChildren(child.props.children).map((inner) =>
          isValidElement(inner)
            ? cloneElement(inner, { key: `${child.key}${inner.key}` })
            : inner,
        )
      : [child],
  );
}

/** A view may not hold bare strings, so each run of them becomes one Text. */
export function withTextRuns(
  children: ReactNode,
  lines?: number,
): ReactElement[] {
  const out: ReactElement[] = [];
  let run = "";
  const flush = () => {
    if (run.trim())
      out.push(
        <Text
          key={`run-${out.length}`}
          className={lines ? `line-clamp-${lines}` : undefined}
        >
          {run}
        </Text>,
      );
    run = "";
  };
  for (const child of flatChildren(children)) {
    if (isTextRun(child)) {
      run += String(child);
      continue;
    }
    flush();
    if (isValidElement(child)) out.push(child);
  }
  flush();
  return out;
}

/** Rows of equal cells: a phone has no CSS grid. A short last row keeps the cells' width. */
function inColumns(items: ReactElement[], columns: number, box: string) {
  const gap = box.split(" ").filter((name) => name.startsWith("gap-"));
  const rows: ReactElement[][] = [];
  for (let start = 0; start < items.length; start += columns)
    rows.push(items.slice(start, start + columns));
  return rows.map((row) => (
    <View key={row[0].key} className={cn("flex-row", gap)}>
      {row.map((item) => (
        <View key={item.key} className="flex-1">
          {item}
        </View>
      ))}
      {row.length < columns && <View style={{ flex: columns - row.length }} />}
    </View>
  ));
}

function overlapped(items: ReactElement[], overlap: number) {
  return items.map((item, index) => (
    <View key={item.key} style={index > 0 && { marginLeft: -overlap }}>
      {item}
    </View>
  ));
}

function divided(items: ReactElement[], divider: string) {
  return items.map((item, index) => (
    <View key={item.key} className={index > 0 ? divider : undefined}>
      {item}
    </View>
  ));
}

export interface BoxProps {
  className?: string;
  style?: StyleProp<ViewStyle>;
  role?: "status" | "img";
  "aria-label"?: string;
  "aria-busy"?: boolean | "true";
  children?: ReactNode;
}

/** Web's on-media: a box over a picture or a gradient is dark in both themes, all the way down. */
const ON_MEDIA = /(?:^|\s)on-media(?=\s|$)/;

export function Box({ className = "", ...props }: BoxProps) {
  if (!ON_MEDIA.test(className))
    return <PlainBox className={className} {...props} />;
  return (
    <ScopedTheme theme="dark">
      <PlainBox className={className.replace(ON_MEDIA, "")} {...props} />
    </ScopedTheme>
  );
}

function PlainBox({
  className,
  style,
  role,
  "aria-label": label,
  "aria-busy": isBusy,
  children,
}: BoxProps) {
  const { box, text, lines, columns, overlap, divider } =
    nativeClasses(className);
  const inherited = cn(useInheritedTextStyle(), text);
  let content = withTextRuns(children, lines);
  if (overlap) content = overlapped(content, overlap);
  if (divider) content = divided(content, divider);
  return (
    <InheritedTextStyle.Provider value={inherited}>
      <View
        className={box}
        style={style}
        role={role}
        aria-label={label}
        aria-busy={Boolean(isBusy)}
      >
        {columns ? inColumns(content, columns, box) : content}
      </View>
    </InheritedTextStyle.Provider>
  );
}
