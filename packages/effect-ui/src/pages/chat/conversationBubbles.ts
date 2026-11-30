import { Component, Mount, type View } from "@effect/ui";
import { Markdown, MarkdownParser } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Effect, Option, Schema, Stream } from "effect";
import {
  type ChatTurn,
  type ConversationMessage,
  DEFAULT_LOADING_TEXT,
  splitMessageByBreaks,
} from "./conversationData";
import { parseDate } from "./date";
import { getEmojiCount, isOnlyEmojis } from "./emoji";
import { GLYPHS } from "./icons";

/**
 * The transcript's plain-text markup: the markdown renderer's overrides, the
 * user and bot bubbles, and the loading indicator. Classes are copied from
 * apps/web's ChatBubbleUser, ChatBubbleBot + TextBubble, MarkdownRenderer and
 * LoadingIndicator.
 */

type ConversationH = H<typeof ConversationMessage.Type>;

// ---------------------------------------------------------------------------
// Exact classes
// ---------------------------------------------------------------------------

// MarkdownRenderer's two colour sets, from onboarding's chat bubble port.
const PROSE_BOT_CLASS =
  "prose fadein-style max-w-none dark:prose-invert text-white";
const PROSE_USER_CLASS =
  "prose fadein-style max-w-none text-black [--tw-prose-body:#000] [--tw-prose-headings:#000] [--tw-prose-bold:#000] [--tw-prose-links:#000] [--tw-prose-code:#000]";

// Streamdown's block wrapper inside the prose container.
const MARKDOWN_WRAPPER =
  "space-y-4 whitespace-normal [&>*:first-child]:mt-0 [&>*:last-child]:mb-0";

const LINK_DARK =
  "inline-flex cursor-pointer items-center gap-1 rounded-sm px-1 text-sm font-medium transition-all bg-primary/20 text-primary hover:text-white hover:underline";
const LINK_LIGHT =
  "inline-flex cursor-pointer items-center gap-1 rounded-sm px-1 text-sm font-medium transition-all bg-black/10 text-black underline hover:bg-black/20";

const AVATAR =
  "relative flex size-8 shrink-0 overflow-hidden rounded-full rounded-full bg-black";
const AVATAR_FALLBACK =
  "bg-muted flex size-full items-center justify-center rounded-full";

// ---------------------------------------------------------------------------
// Icons
// ---------------------------------------------------------------------------

const glyph = (
  h: ConversationH,
  name: string,
  size: number,
  className?: string,
) =>
  h.svg
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("width", String(size))
    .attr("height", String(size))
    .attr("viewBox", "0 0 24 24")
    .attr("fill", "currentColor")
    .attr("stroke", "none")
    .attr("stroke-width", "0")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round")
    .class(className)
    .children(
      (GLYPHS[name] ?? GLYPHS.Tools ?? { paths: [] }).paths.map((path) =>
        h.path
          .attr("d", path.d)
          .attr("fill", "currentColor")
          .attr("fill-rule", path.fillRule),
      ),
    );

const GaiaLogo = (h: ConversationH) =>
  h.div
    .class("absolute bottom-0 left-0 z-5 transition duration-900")
    .children(
      h.img
        .attr("alt", "GAIA Logo")
        .attr("src", "/images/logos/logo.webp")
        .attr("width", "30")
        .attr("height", "30"),
    );

// ---------------------------------------------------------------------------
// Markdown
// ---------------------------------------------------------------------------

const parseMarkdown = (content: string) => {
  try {
    return MarkdownParser.parseMarkdown(withHardLineBreaks(content));
  } catch {
    return undefined;
  }
};

/**
 * `remark-breaks` (React's MarkdownRenderer) turns a single newline into
 * `<br>`; CommonMark does not. Two trailing spaces make it a hard break, and
 * fenced code keeps its newlines untouched.
 */
const withHardLineBreaks = (source: string): string => {
  const lines = source.split("\n");
  const output: string[] = [];
  let inFence = false;

  lines.forEach((line, index) => {
    if (/^\s*(?:```|~~~)/.test(line)) {
      inFence = !inFence;
      output.push(line);
      return;
    }

    const next = lines[index + 1];
    const breaksLine =
      !inFence &&
      line.trim() !== "" &&
      next !== undefined &&
      next.trim() !== "";
    output.push(breaksLine ? `${line}  ` : line);
  });

  return output.join("\n");
};

// ---------------------------------------------------------------------------
// OpenUI and tool cards: plain-text gaps
// ---------------------------------------------------------------------------
//
// `:::openui … :::` blocks and stored `tool_data` are generative cards and tool
// cards in React, both rendered by React component registries (OpenUI's
// Library and the tool registry). Neither is ported, so a block renders as a
// labelled source panel and tool results as a labelled name list. They are
// deliberately not styled as cards.

const OPENUI_OPEN = ":::openui";
const OPENUI_CLOSE = "\n:::";

interface ContentSegment {
  readonly type: "markdown" | "openui";
  readonly content: string;
  readonly complete: boolean;
}

/** `parseOpenUISegments` from libs/shared/ts/src/utils/openui-parser.ts. */
export const parseOpenUISegments = (
  text: string,
): readonly ContentSegment[] => {
  if (!text.includes(OPENUI_OPEN)) {
    return [{ type: "markdown", content: text, complete: true }];
  }

  const segments: ContentSegment[] = [];
  let cursor = 0;

  while (cursor < text.length) {
    const open = text.indexOf(OPENUI_OPEN, cursor);
    if (open === -1) {
      const rest = text.slice(cursor);
      if (rest !== "")
        segments.push({ type: "markdown", content: rest, complete: true });
      break;
    }

    if (open > cursor) {
      const before = text.slice(cursor, open);
      if (before.trim() !== "") {
        segments.push({ type: "markdown", content: before, complete: true });
      }
    }

    const contentStart = open + OPENUI_OPEN.length;
    let close = text.indexOf(OPENUI_CLOSE, contentStart);
    // A `:::` immediately followed by `openui` opens a nested block; skip it.
    while (
      close !== -1 &&
      text.slice(close + OPENUI_CLOSE.length).startsWith("openui")
    ) {
      close = text.indexOf(OPENUI_CLOSE, close + OPENUI_CLOSE.length);
    }

    if (close === -1) {
      segments.push({
        type: "openui",
        content: text.slice(contentStart).trim(),
        complete: false,
      });
      break;
    }

    segments.push({
      type: "openui",
      content: text.slice(contentStart, close).trim(),
      complete: true,
    });
    cursor = close + OPENUI_CLOSE.length;
  }

  return segments;
};

const gapPanel = <Msg>(
  h: H<Msg>,
  label: string,
  detail: string,
  marker: string,
  source: readonly View.Content<Msg, never>[],
) =>
  h.div
    .attr("data-card-fallback", marker)
    .class("my-2 rounded-xl border border-zinc-700/70 bg-zinc-900/50 p-4")
    .children(
      h.div
        .class("flex flex-wrap items-center gap-2 text-xs")
        .children(
          h.span.class("font-medium text-zinc-300").children(label),
          h.span.class("text-zinc-500").children(detail),
        ),
      ...source,
    );

const OpenUiFallback = (h: ConversationH, content: string, complete: boolean) =>
  gapPanel(
    h,
    "Generative UI card",
    complete
      ? "the OpenUI renderer is not ported; card source below"
      : "still streaming; the OpenUI renderer is not ported",
    "openui",
    [
      h.pre
        .class(
          "mt-3 max-h-72 overflow-auto rounded-lg bg-zinc-950/70 p-3 font-mono text-xs text-zinc-400",
        )
        .children(h.code.children(content)),
    ],
  );

const ToolFallback = (h: ConversationH, tools: readonly string[]) =>
  tools.length === 0
    ? null
    : gapPanel(
        h,
        `${tools.length} tool result${tools.length === 1 ? "" : "s"}`,
        "the tool-card registry is not ported; names only",
        "tool",
        [
          h.ul
            .class("mt-2 flex flex-col gap-1 font-mono text-xs text-zinc-400")
            .children(tools.map((name) => h.li.key(name).children(name))),
        ],
      );

const HEADING_CLASS: Readonly<Record<number, string | undefined>> = {
  1: "mt-6 mb-4 text-3xl font-bold",
  2: "mt-5 mb-3 text-2xl font-bold",
  3: "mt-4 mb-2 text-xl font-bold",
};

const headingBuilder = <Msg>(view: H<Msg>, level: number) => {
  const tags = [view.h1, view.h2, view.h3, view.h4, view.h5, view.h6];
  return tags[Math.min(Math.max(level, 1), 6) - 1] ?? view.h6;
};

// ---------------------------------------------------------------------------
// Code blocks
// ---------------------------------------------------------------------------

/**
 * The fenced-code frame from apps/web's StandardCodeBlock: a toolbar with the
 * language, download and copy, over a Prism-styled code area. Syntax colours
 * are a strings/comments/numbers subset of Prism's vscDarkPlus, not the full
 * tokenizer; the frame, gutter, type and spacing match exactly.
 */
const LANGUAGE_ICONS: Readonly<Record<string, string>> = {
  javascript: "devicon-javascript-plain",
  typescript: "devicon-typescript-plain",
  python: "devicon-python-plain",
  java: "devicon-java-plain",
  cpp: "devicon-cplusplus-plain",
  c: "devicon-c-plain",
  csharp: "devicon-csharp-plain",
  php: "devicon-php-plain",
  ruby: "devicon-ruby-plain",
  go: "devicon-go-plain",
  rust: "devicon-rust-plain",
  swift: "devicon-swift-plain",
  kotlin: "devicon-kotlin-plain",
  scala: "devicon-scala-plain",
  html: "devicon-html5-plain",
  css: "devicon-css3-plain",
  scss: "devicon-sass-plain",
  sass: "devicon-sass-plain",
  json: "devicon-json-plain",
  yaml: "devicon-yaml-plain",
  yml: "devicon-yaml-plain",
  markdown: "devicon-markdown-plain",
  sql: "devicon-postgresql-plain",
  shell: "devicon-bash-plain",
  bash: "devicon-bash-plain",
  zsh: "devicon-bash-plain",
  powershell: "devicon-powershell-plain",
  dockerfile: "devicon-docker-plain",
  jsx: "devicon-react-plain",
  tsx: "devicon-react-plain",
  vue: "devicon-vuejs-plain",
  svelte: "devicon-svelte-plain",
  react: "devicon-react-plain",
  angular: "devicon-angularjs-plain",
  node: "devicon-nodejs-plain",
  nodejs: "devicon-nodejs-plain",
  express: "devicon-express-plain",
  django: "devicon-django-plain",
  flask: "devicon-flask-plain",
  graphql: "devicon-graphql-plain",
  mongodb: "devicon-mongodb-plain",
  mysql: "devicon-mysql-plain",
  postgresql: "devicon-postgresql-plain",
};

const CODE_FONT =
  'Menlo, Monaco, Consolas, "Andale Mono", "Ubuntu Mono", "Courier New", monospace';

// react-syntax-highlighter's vscDarkPlus, as inline styles (Prism sets them inline).
const CODE_PRE_STYLE = {
  color: "rgb(212, 212, 212)",
  fontSize: "13px",
  textShadow: "none",
  fontFamily: CODE_FONT,
  direction: "ltr",
  textAlign: "left",
  whiteSpace: "pre",
  wordSpacing: "normal",
  wordBreak: "normal",
  lineHeight: "1.5",
  tabSize: "4",
  hyphens: "none",
  padding: "1em",
  margin: "0.5em 0px",
  overflow: "auto",
  background: "rgb(30, 30, 30)",
} as const;

const CODE_HTML_STYLE = {
  whiteSpace: "pre",
  color: "rgb(212, 212, 212)",
  fontSize: "13px",
  textShadow: "none",
  fontFamily: CODE_FONT,
  direction: "ltr",
  textAlign: "left",
  wordSpacing: "normal",
  wordBreak: "normal",
  lineHeight: "1.5",
  tabSize: "4",
  hyphens: "none",
} as const;

const LINE_NUMBER_STYLE = {
  display: "inline-block",
  minWidth: "1.25em",
  paddingRight: "1em",
  textAlign: "right",
  userSelect: "none",
  color: "rgb(106, 153, 85)",
} as const;

// The same vscDarkPlus colours Prism gives a string, comment and number.
const STRING_COLOR = "rgb(206, 145, 120)";
const COMMENT_COLOR = "rgb(106, 153, 85)";
const NUMBER_COLOR = "rgb(181, 206, 168)";

interface CodeToken {
  readonly text: string;
  readonly color?: string;
}

const quoteEnd = (line: string, start: number): number => {
  const quote = line[start];
  let index = start + 1;
  while (index < line.length) {
    if (line[index] === "\\") {
      index += 2;
      continue;
    }
    if (line[index] === quote) return index + 1;
    index += 1;
  }
  return line.length;
};

/** Single-line tokenizer: strings, then comments, then numbers. */
const highlightLine = (line: string): readonly CodeToken[] => {
  const tokens: CodeToken[] = [];
  let plain = "";
  let index = 0;

  const flush = () => {
    if (plain === "") return;
    tokens.push({ text: plain });
    plain = "";
  };

  while (index < line.length) {
    const char = line[index] ?? "";
    const rest = line.slice(index);
    const previous = index === 0 ? "" : (line[index - 1] ?? "");

    if (
      rest.startsWith("//") ||
      (char === "#" && (index === 0 || /\s/.test(previous)))
    ) {
      flush();
      tokens.push({ text: rest, color: COMMENT_COLOR });
      return tokens;
    }

    if (char === '"' || char === "'" || char === "`") {
      const end = quoteEnd(line, index);
      flush();
      tokens.push({ text: line.slice(index, end), color: STRING_COLOR });
      index = end;
      continue;
    }

    if (/[0-9]/.test(char) && !/[A-Za-z0-9_]/.test(previous)) {
      const match = /^[0-9][0-9._]*/.exec(rest);
      if (match !== null) {
        flush();
        tokens.push({ text: match[0], color: NUMBER_COLOR });
        index += match[0].length;
        continue;
      }
    }

    plain += char;
    index += 1;
  }

  flush();
  return tokens;
};

const TOOLBAR_BUTTON =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 gap-2 rounded-small px-0 !gap-0 transition-transform-colors-opacity motion-reduce:transition-none bg-transparent data-[hover=true]:bg-default/40 min-w-8 w-8 h-8 text-xs text-zinc-400 hover:text-gray-300";

const CodeArgs = Schema.Struct({ value: Schema.String });

const CopyCode = Mount.makeStream(
  "Chat/CopyCode",
  { args: CodeArgs },
  (node: HTMLElement, args) =>
    Stream.callback<never>((_queue) =>
      Effect.gen(function* () {
        yield* Effect.acquireRelease(
          Effect.sync(() => {
            const onClick = (): void => {
              void navigator.clipboard
                ?.writeText(args.value)
                .catch(() => undefined);
            };
            node.addEventListener("click", onClick);
            return () => node.removeEventListener("click", onClick);
          }),
          (cleanup) => Effect.sync(cleanup),
        );

        yield* Effect.never;
      }),
    ),
);

const DOWNLOAD_EXTENSIONS: Readonly<Record<string, string>> = {
  javascript: "js",
  typescript: "ts",
  python: "py",
  java: "java",
  cpp: "cpp",
  c: "c",
  csharp: "cs",
  php: "php",
  ruby: "rb",
  go: "go",
  rust: "rs",
  swift: "swift",
  kotlin: "kt",
  scala: "scala",
  html: "html",
  css: "css",
  scss: "scss",
  sass: "scss",
  json: "json",
  xml: "xml",
  yaml: "yaml",
  yml: "yml",
  markdown: "md",
  sql: "sql",
  shell: "sh",
  bash: "sh",
  zsh: "sh",
  powershell: "ps1",
  dockerfile: "dockerfile",
  jsx: "jsx",
  tsx: "tsx",
  vue: "vue",
  svelte: "svelte",
};

const DownloadCode = Mount.makeStream(
  "Chat/DownloadCode",
  { args: Schema.Struct({ value: Schema.String, language: Schema.String }) },
  (node: HTMLElement, args) =>
    Stream.callback<never>((_queue) =>
      Effect.gen(function* () {
        yield* Effect.acquireRelease(
          Effect.sync(() => {
            const onClick = (): void => {
              const extension = DOWNLOAD_EXTENSIONS[args.language] ?? "txt";
              const blob = new Blob([args.value], { type: "text/plain" });
              const url = URL.createObjectURL(blob);
              const link = document.createElement("a");
              link.href = url;
              link.download = `code.${extension}`;
              document.body.appendChild(link);
              link.click();
              document.body.removeChild(link);
              URL.revokeObjectURL(url);
            };
            node.addEventListener("click", onClick);
            return () => node.removeEventListener("click", onClick);
          }),
          (cleanup) => Effect.sync(cleanup),
        );

        yield* Effect.never;
      }),
    ),
);

/**
 * devicon ships its fonts from a CDN stylesheet that React's languageIcons.ts
 * appends at import time; the Effect page never imports that module.
 */
const LoadDevicon = Mount.make("Chat/LoadDevicon", {}, () =>
  Effect.sync(() => {
    if (document.querySelector('link[href*="devicon"]') !== null) return;
    const link = document.createElement("link");
    link.rel = "stylesheet";
    link.type = "text/css";
    link.href =
      "https://cdn.jsdelivr.net/gh/devicons/devicon@latest/devicon.min.css";
    document.head.appendChild(link);
  }).pipe(Effect.as(Component.noop)),
);

const codeToolbar = (h: ConversationH, language: string, value: string) => {
  const iconClass = LANGUAGE_ICONS[language];

  return h.div
    .class(
      "sticky! top-0 mb-[-0.5em] flex items-center justify-between rounded-t-xl! rounded-b-none! bg-zinc-900 px-4 py-1 text-white",
    )
    .children(
      h.span
        .class("monospace flex items-center gap-2 font-mono text-xs")
        .children(
          iconClass === undefined
            ? null
            : h.div
                .class("text-base")
                .children(
                  h.i.class(`${iconClass} colored`).onMount(LoadDevicon()),
                ),
          language,
        ),
      h.div.class("flex items-center gap-1").children(
        h.button
          .attr("type", "button")
          .attr("aria-label", "Download code")
          .class(TOOLBAR_BUTTON)
          .onMount(DownloadCode({ value, language }))
          .children(glyph(h, "Download01", 18)),
        h.button
          .attr("type", "button")
          .attr("aria-label", "Copy code")
          .class(TOOLBAR_BUTTON)
          .onMount(CopyCode({ value }))
          .children(glyph(h, "Copy01", 18)),
      ),
    );
};

const codeBlock = (h: ConversationH, language: string, value: string) => {
  const source = value.replace(/\n$/, "");
  const lines = source.split("\n");

  return h.pre.class("font-serif! text-wrap").children(
    h.div.class("relative my-2 flex flex-col gap-0 rounded-xl").children(
      codeToolbar(h, language, source),
      h.pre
        .class("overflow-x-auto rounded-b-xl")
        .style(CODE_PRE_STYLE)
        .children(
          h.code
            .class(`language-${language}`)
            .style(CODE_HTML_STYLE)
            .children(
              lines.flatMap((line, index) => [
                h.span
                  .attr("style", inlineStyle(LINE_NUMBER_STYLE))
                  .class("linenumber react-syntax-highlighter-line-number")
                  .children(String(index + 1)),
                ...highlightLine(line).map((token) =>
                  token.color === undefined
                    ? token.text
                    : h.span
                        .attr("style", `color: ${token.color};`)
                        .class("token")
                        .children(token.text),
                ),
                index === lines.length - 1 ? null : "\n",
              ]),
            ),
        ),
    ),
  );
};

const inlineStyle = (
  style: Readonly<Record<string, string | number>>,
): string =>
  Object.entries(style)
    .map(([property, value]) => `${kebab(property)}: ${String(value)};`)
    .join(" ");

const kebab = (property: string): string =>
  property.replace(/[A-Z]/g, (letter) => `-${letter.toLowerCase()}`);

/**
 * `remark-smartypants`, which React's markdown pipeline runs: apostrophes and
 * quotes curl, `--` becomes a dash and three dots an ellipsis. Applied to text
 * nodes only, so code and URLs stay verbatim.
 */
const smartText = (text: string): string =>
  text
    .replace(/(\w)'(\w)/g, "$1\u2019$2")
    .replace(/(^|[\s([{])'/g, "$1\u2018")
    .replace(/'/g, "\u2019")
    .replace(/"(?=[^\s"”])/g, "\u201c")
    .replace(/"/g, "\u201d")
    .replace(/---/g, "\u2014")
    .replace(/--/g, "\u2013")
    .replace(/\.\.\./g, "\u2026");

const markdownBody = (
  h: ConversationH,
  content: string,
  lightBackground: boolean,
) => {
  const document = parseMarkdown(content);
  const blocks =
    document === undefined
      ? [h.p.class("mb-4 last:mb-0 whitespace-pre-wrap").children(content)]
      : Markdown.viewBlocks(h, document, {
          views: {
            Text: (_view, text) => smartText(text.value),
            Heading: (view, { level }, children) =>
              (headingBuilder(view, level) as typeof view.h1)
                .class(HEADING_CLASS[level])
                .children(children),
            Paragraph: (view, _paragraph, children) =>
              view.p.class("mb-4 last:mb-0").children(children),
            // Streamdown renders **bold** as a font-semibold span, not a
            // browser-default <strong> (700); the 100-weight difference widens
            // the bubble by ~1.6px.
            Strong: (view, _strong, children) =>
              view.strong.class("font-semibold").children(children),
            List: (view, { isOrdered }, items) =>
              (isOrdered
                ? view.ol.class("mb-4 list-decimal pl-6")
                : view.ul.class("mb-4 list-disc pl-6")
              ).children(items),
            ListItem: (view, _item, children) =>
              view.li.class("mb-2").children(children),
            Blockquote: (view, _quote, children) =>
              view.blockquote
                .class("my-2 border-gray-300 bg-gray-300/10 py-3 pl-4 italic")
                .children(children),
            ThematicBreak: (view) =>
              view.hr.class("my-8 border-t border-zinc-700"),
            Link: (view, { url }, children) =>
              view.a
                .attr("href", url)
                .attr("target", "_blank")
                .attr("rel", "noopener noreferrer")
                .class(lightBackground ? LINK_LIGHT : LINK_DARK)
                .children(children),
            InlineCode: (view, { value }) =>
              view.code
                .class("rounded-md bg-zinc-900 px-2 py-1 text-sm text-zinc-400")
                .children(value),
            CodeBlock: (view, { language, value }) =>
              codeBlock(view, language.pipe(Option.getOrElse(() => "")), value),
            Table: (view, _table, header, body) =>
              view.div
                .class(
                  "markdown-table my-4 overflow-x-auto rounded-3xl bg-zinc-900 p-3",
                )
                .children(
                  view.table
                    .class(
                      "min-w-full border-separate border-spacing-0 text-sm",
                    )
                    .children(header, body),
                ),
            TableRow: (view, _row, cells) =>
              view.tr.class("transition-colors").children(cells),
            TableCell: (view, _cell, children, _alignment, isHeader) =>
              (isHeader ? view.th : view.td)
                .class(
                  isHeader
                    ? "px-3 pb-3 pt-1 text-left text-xs font-medium tracking-wide text-zinc-500 bg-zinc-900"
                    : "border-b border-zinc-700/50 bg-zinc-800 px-3 py-3 text-zinc-100",
                )
                .children(children),
          },
        });

  return h.div
    .class(lightBackground ? PROSE_USER_CLASS : PROSE_BOT_CLASS)
    .children(h.div.class(MARKDOWN_WRAPPER).children(blocks));
};

// ---------------------------------------------------------------------------
// Bubbles
// ---------------------------------------------------------------------------

/** `splitMessageByBreaks` lives above; this only keeps the visible parts. */
const messageBreakParts = (
  text: string,
): ReadonlyArray<{ readonly part: string; readonly index: number }> =>
  splitMessageByBreaks(text).map((part, index) => ({ part, index }));

const MarkdownPart = (
  h: ConversationH,
  text: string,
  options: {
    readonly key: string;
    readonly isFirst: boolean;
    readonly isLast: boolean;
    readonly isSingle: boolean;
  },
) => {
  const emojiOnly = isOnlyEmojis(text);
  const emojiCount = emojiOnly ? getEmojiCount(text) : 0;

  let bubbleClassName = "imessage-bubble imessage-from-them";
  let groupedClasses =
    options.isSingle || options.isLast
      ? "imessage-grouped-last"
      : options.isFirst
        ? "imessage-grouped-first mb-1.5"
        : "imessage-grouped-middle mb-1.5";
  let textClass = "";

  if (emojiOnly) {
    if (emojiCount === 1) {
      bubbleClassName = "select-none";
      groupedClasses = "";
      textClass = "text-[4rem] leading-none";
    } else if (emojiCount === 2) {
      textClass = "text-5xl";
    } else if (emojiCount === 3) {
      textClass = "text-4xl";
    }
  }

  const segments = parseOpenUISegments(text);

  return h.div
    .key(options.key)
    .class(`${bubbleClassName} ${groupedClasses}`)
    .children(
      h.div
        .class(textClass)
        .children(
          h.div
            .class("flex flex-col gap-3")
            .children(
              segments.map((segment) =>
                segment.type === "openui"
                  ? OpenUiFallback(h, segment.content, segment.complete)
                  : markdownBody(h, segment.content, false),
              ),
            ),
        ),
    );
};

const FailedResponse = (h: ConversationH, error: string, partial: boolean) => {
  if (partial) {
    return h.div
      .class("mt-1 flex items-center gap-2 text-zinc-400")
      .children(
        glyph(h, "Alert01", 15, "shrink-0"),
        h.span.class("text-xs").children("Response was cut short"),
      );
  }

  return h.div
    .class("imessage-bubble imessage-from-them imessage-grouped-last")
    .children(
      h.div
        .class("flex items-start gap-2")
        .children(
          glyph(h, "Alert01", 17, "mt-0.5 shrink-0 text-zinc-400"),
          h.div
            .class("flex flex-col items-start gap-1.5")
            .children(
              h.div
                .class("flex flex-col gap-0.5")
                .children(
                  h.span
                    .class("text-sm text-zinc-200")
                    .children("This response failed"),
                  h.span
                    .class("line-clamp-2 text-xs text-zinc-400")
                    .children(error),
                ),
            ),
        ),
    );
};

const USER_TEXT_STYLE = "max-w-[30vw] select-text text-[15px]";

const userBubbleTextClass = (
  emojiOnly: boolean,
  emojiCount: number,
): string => {
  const base = "flex max-w-[30vw] text-wrap whitespace-pre-wrap select-text";
  if (!emojiOnly) return base;
  if (emojiCount === 1) return `${base} text-5xl leading-none`;
  if (emojiCount === 2) return `${base} text-4xl`;
  if (emojiCount === 3) return `${base} text-3xl`;
  return base;
};

const Avatar = (h: ConversationH) =>
  h.div.class("min-w-10").children(
    h.span
      .attr("data-slot", "avatar")
      .class(AVATAR)
      .children(
        h.span
          .attr("data-slot", "avatar-fallback")
          .class(AVATAR_FALLBACK)
          .children(
            h.img
              .attr("src", "/images/avatars/default.webp")
              .attr("width", "35")
              .attr("height", "35")
              .attr("alt", "Default profile picture"),
          ),
      ),
  );

/** ChatBubbleUserFooter: the quiet timestamp + actions row, revealed on hover. */
const UserFooter = (h: ConversationH, turn: ChatTurn) =>
  h.div
    .class(
      "flex flex-col items-end gap-1 pr-13 pb-1 opacity-0 transition-all group-hover:opacity-100",
    )
    .children(
      turn.date
        ? h.span
            .class("flex flex-col text-xs text-zinc-400 select-text")
            .children(parseDate(turn.date))
        : null,
      // The actions row (copy/reply/pin/…) is not ported; its 30px keeps the
      // bubble's geometry identical at rest.
      h.div
        .attr("aria-hidden", "true")
        .attr("style", "height:30px")
        .class("flex w-fit items-center"),
    );

/** A bot turn renders when it has text or a failure to show. */
export const rendersAsBot = (turn: ChatTurn | undefined): boolean => {
  if (turn?.role !== "bot") return false;
  return (
    splitMessageByBreaks(turn.text).length > 0 ||
    (turn.error !== null && turn.error !== undefined && turn.error.length > 0)
  );
};

/** Whether the next/previous visible bubble in a direction is a bot bubble. */
export const hasBotInDirection = (
  turns: readonly ChatTurn[],
  index: number,
  step: 1 | -1,
): boolean => {
  for (
    let cursor = index + step;
    cursor >= 0 && cursor < turns.length;
    cursor += step
  ) {
    const candidate = turns[cursor];
    if (candidate?.role !== "bot") return false;
    if (rendersAsBot(candidate)) return true;
  }
  return false;
};

export const UserBubble = (h: ConversationH, turn: ChatTurn) => {
  const emojiOnly = isOnlyEmojis(turn.text);
  const emojiCount = emojiOnly ? getEmojiCount(turn.text) : 0;
  const bubbleClassName =
    emojiOnly && emojiCount === 1
      ? "select-none"
      : "imessage-bubble imessage-from-me";

  return h.div
    .attr("style", "content-visibility:auto;contain-intrinsic-size:0 80px")
    .class("group flex w-full justify-end gap-3")
    .children(
      h.div.class("flex flex-col items-end gap-1").children(
        h.div
          .attr("id", turn.id)
          .class("flex items-end gap-1")
          .children(
            h.div
              .class(
                "chat_bubble_container user transition-opacity duration-300 opacity-100",
              )
              .children(
                turn.text.trim().length > 0
                  ? h.div
                      .class(`relative ${bubbleClassName}`)
                      .children(
                        emojiOnly
                          ? h.div
                              .class(userBubbleTextClass(emojiOnly, emojiCount))
                              .children(turn.text)
                          : h.div
                              .class(USER_TEXT_STYLE)
                              .children(markdownBody(h, turn.text, true)),
                      )
                  : null,
              ),
            Avatar(h),
          ),
        UserFooter(h, turn),
      ),
    );
};

const BotFooter = (
  h: ConversationH,
  turn: ChatTurn,
  disableActions: boolean,
  loading: boolean,
) => {
  const rowClass = disableActions
    ? "hidden"
    : loading
      ? "opacity-0!"
      : "opacity-100";

  return h.div.class("ml-10.75 flex flex-col").children(
    h.div
      .class(`flex flex-col transition-all ${rowClass}`)
      .attr(
        "style",
        disableActions
          ? "opacity:1;visibility:visible"
          : "opacity:0;visibility:hidden",
      )
      .children(
        !disableActions && turn.date
          ? h.span
              .class(
                "text-opacity-40 flex flex-col p-1 py-2 text-xs text-nowrap text-zinc-400 select-text",
              )
              .children(parseDate(turn.date))
          : null,
        !disableActions
          ? h.div
              .attr("aria-hidden", "true")
              .attr("style", "height:30px")
              .class("flex w-fit items-center")
          : null,
      ),
  );
};

export const BotBubble = (
  h: ConversationH,
  turn: ChatTurn,
  options: {
    readonly showAvatar: boolean;
    readonly groupedWithNext: boolean;
    readonly groupedWithPrev: boolean;
    readonly suppressForBusy: boolean;
  },
) => {
  const parts = messageBreakParts(turn.text);
  const showsText = parts.length > 0;
  const error = turn.error ?? null;
  const hasErrorOnly = !showsText && error !== null && error.length > 0;
  if (!showsText && !hasErrorOnly) return null;

  const disableActions = options.groupedWithNext || options.suppressForBusy;
  const showChrome = showsText || hasErrorOnly;
  const showAvatar = options.showAvatar && showChrome;

  return h.div
    .attr("id", turn.id)
    .class(`relative flex flex-col ${options.groupedWithPrev ? "mt-1.5" : ""}`)
    .children(
      h.div.class("relative").children(
        showAvatar ? GaiaLogo(h) : null,
        h.div.class("chatbubblebot_parent pl-10.75").children(
          h.div.class("flex w-full flex-col gap-2").children(
            h.div.class("chat_bubble_container").children(
              h.div.class("flex flex-col").children(
                parts.map(({ part, index }, visibleIndex) =>
                  MarkdownPart(h, part, {
                    key: `part-${index}`,
                    isFirst: visibleIndex === 0,
                    isLast: visibleIndex === parts.length - 1,
                    isSingle: parts.length === 1,
                  }),
                ),
                ToolFallback(h, turn.tools ?? []),
                showsText && error !== null && error.length > 0
                  ? FailedResponse(h, error, true)
                  : null,
                hasErrorOnly ? FailedResponse(h, error ?? "", false) : null,
              ),
            ),
          ),
        ),
      ),
      showChrome ? BotFooter(h, turn, disableActions, turn.loading) : null,
    );
};

// ---------------------------------------------------------------------------
// Loading indicator
// ---------------------------------------------------------------------------

const WAVE_DELAYS = [0, 0.12, 0.24, 0.12, 0.24, 0.36, 0.24, 0.36, 0.48];

/** WaveSpinnerSquare from components/shared, as raw CSS. */
const WaveSpinner = (h: ConversationH) =>
  h.div
    .class("flex items-center justify-center w-fit")
    .children(
      h.div
        .class("relative flex items-center justify-center")
        .children(
          h.div
            .class("relative grid grid-cols-3 gap-0.5")
            .children(
              WAVE_DELAYS.map((delay, index) =>
                h.div
                  .key(`wave-${index}`)
                  .class("w-1.5 h-1.5")
                  .attr(
                    "style",
                    `background-color:#00bbff;animation:waveDiagTLAnimation 0.7s ease-out infinite;animation-delay:${delay}s`,
                  ),
              ),
            ),
        ),
    );

export const LoadingIndicator = (h: ConversationH, text: string) =>
  h.div
    .class("flex items-center gap-4 text-sm font-medium pt-2 mt-3 pl-11.5")
    .children(
      WaveSpinner(h),
      h.span
        .class(
          "animate-shine bg-size-[200%_100%] bg-clip-text text-transparent w-fit",
        )
        .attr(
          "style",
          "background-image:linear-gradient(90deg, rgb(255 255 255 / 0.3) 20%, rgb(255 255 255) 50%, rgb(255 255 255 / 0.3) 80%)",
        )
        .children(text.length > 0 ? text : DEFAULT_LOADING_TEXT),
    );
