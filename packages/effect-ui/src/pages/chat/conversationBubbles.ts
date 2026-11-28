import { Markdown, MarkdownParser } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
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

const HEADING_CLASS: Readonly<Record<number, string | undefined>> = {
  1: "mt-6 mb-4 text-3xl font-bold",
  2: "mt-5 mb-3 text-2xl font-bold",
  3: "mt-4 mb-2 text-xl font-bold",
};

const headingBuilder = <Msg>(view: H<Msg>, level: number) => {
  const tags = [view.h1, view.h2, view.h3, view.h4, view.h5, view.h6];
  return tags[Math.min(Math.max(level, 1), 6) - 1] ?? view.h6;
};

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
            Heading: (view, { level }, children) =>
              (headingBuilder(view, level) as typeof view.h1)
                .class(HEADING_CLASS[level])
                .children(children),
            Paragraph: (view, _paragraph, children) =>
              view.p.class("mb-4 last:mb-0").children(children),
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
            CodeBlock: (view, { value }) =>
              view.pre
                .class(
                  "my-2 overflow-x-auto rounded-xl bg-zinc-900 p-4 text-xs text-zinc-400",
                )
                .children(view.code.children(value)),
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

  return h.div
    .key(options.key)
    .class(`${bubbleClassName} ${groupedClasses}`)
    .children(
      h.div
        .class(textClass)
        .children(
          h.div
            .class("flex flex-col gap-3")
            .children(markdownBody(h, text, false)),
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
