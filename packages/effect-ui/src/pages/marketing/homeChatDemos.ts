import type { View } from "@effect/ui";
import type { H } from "@effect/ui/html/Html";
import { HOME_GLYPHS, type HomeGlyphName } from "./homeIcons";

/**
 * The home page's two chat surfaces, ported from
 * apps/web/src/features/landing/components/iphone/{ChatDemo,IPhoneMockup}.tsx
 * and demo/{DemoSidebar,DemoChatHeader,DummyComposer,DemoChatTab}.tsx.
 *
 * Everything here is the resting frame. The React components replay their
 * threads when they scroll into view (`play`, `useStaggeredMessages`, the
 * demo's timer loop) and the sidebar opens from a `window.innerWidth` effect;
 * this port paints the frame before the first tick: an empty thread for the
 * split showcases, the first message for the bots showcase, and the sidebar
 * open only at the `lg` breakpoint the React effect uses.
 *
 * `next/image` is replaced by a plain `<img>` at the same src and box, and
 * `motion` elements by the box they settle into.
 */

// ---------------------------------------------------------------------------
// Glyph
// ---------------------------------------------------------------------------

export const HomeGlyph = <M>(
  h: H<M>,
  name: HomeGlyphName,
  size: number,
  className?: string,
  style?: Readonly<Record<string, string>>,
): View.Content<M, never> => {
  const base = h.svg
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("width", String(size))
    .attr("height", String(size))
    .attr("viewBox", "0 0 24 24")
    .attr("fill", "currentColor")
    .attr("stroke", "none")
    .attr("stroke-width", "0")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round");
  const withClass = className === undefined ? base : base.class(className);
  const svg = style === undefined ? withClass : withClass.style(style);

  return svg.children(
    HOME_GLYPHS[name].map((path, index) => {
      const element = h.path
        .key(String(index))
        .attr("d", path.d)
        .attr("fill", "currentColor");
      return path.fillRule === undefined
        ? element
        : element.attr("fill-rule", path.fillRule);
    }),
  );
};

// ---------------------------------------------------------------------------
// Messages
// ---------------------------------------------------------------------------

export interface ChatMessage {
  readonly from: "me" | "them";
  readonly text: string;
  readonly time?: string;
  /** Delivery ticks next to the time, WhatsApp/Telegram only. */
  readonly status?: "sent" | "delivered" | "read";
}

const TAIL_THEM =
  "M 20 0 L 20 2 A 16 16 0 0 1 4 18 L 0 18 L 0 17.54 A 10 10 0 0 0 7 8 L 7 0 Z";
const TAIL_ME =
  "M 0 0 L 0 2 A 16 16 0 0 0 16 18 L 20 18 L 20 17.54 A 10 10 0 0 1 13 8 L 13 0 Z";

const CurvedBubble = <M>(
  h: H<M>,
  options: {
    readonly from: "me" | "them";
    readonly text: string;
    readonly meta?: View.Content<M, never> | undefined;
    readonly background: string;
    readonly tailColor: string;
    readonly color: string;
    readonly key?: string;
  },
): View.Content<M, never> => {
  const isMe = options.from === "me";
  const inner = h.div
    .style({
      background: options.background,
      color: options.color,
      padding: "7px 13px 8px",
      borderRadius: "18px",
      fontSize: "15.5px",
      lineHeight: "20px",
      letterSpacing: "-0.01em",
      wordBreak: "break-word",
      position: "relative",
      whiteSpace: "pre-wrap",
    })
    .children(options.text, options.meta ?? null);

  return h.div
    .key(options.key ?? "")
    .class("relative")
    .style({ maxWidth: "78%" })
    .children(
      inner,
      h.span.attr("aria-hidden", "true").style({
        position: "absolute",
        bottom: "0",
        [isMe ? "right" : "left"]: "-7px",
        width: "20px",
        height: "18px",
        background: options.tailColor,
        clipPath: `path('${isMe ? TAIL_ME : TAIL_THEM}')`,
      }),
    );
};

const bubbleMeta = <M>(
  h: H<M>,
  options: {
    readonly time: string | undefined;
    readonly color: string;
    readonly display: string;
    readonly status?: "sent" | "delivered" | "read" | undefined;
  },
): View.Content<M, never> | undefined => {
  if (options.time === undefined && options.status === undefined) {
    return undefined;
  }
  return h.span
    .style({
      display: "inline-block",
      verticalAlign: "bottom",
      marginLeft: "6px",
      marginRight: "-2px",
      marginBottom: "-1px",
      fontSize: "12px",
      lineHeight: "14px",
      letterSpacing: "-0.01em",
      whiteSpace: "nowrap",
      opacity: "0.95",
    })
    .children(
      h.span
        .style({
          color: options.color,
          display: options.display,
          alignItems: "center",
          gap: "3px",
        })
        .children(options.time ?? ""),
    );
};

const ThreadGroup = <M>(
  h: H<M>,
  options: {
    readonly key: string;
    readonly from: "me" | "them";
    readonly items: readonly ChatMessage[];
    readonly bubble: (
      message: ChatMessage,
      isLast: boolean,
    ) => View.Content<M, never>;
  },
): View.Content<M, never> =>
  h.div
    .key(options.key)
    .class(
      `flex flex-col ${options.from === "me" ? "items-end" : "items-start"}`,
    )
    .style({ gap: "2px" })
    .children(
      options.items.map((message, index) =>
        options.bubble(message, index === options.items.length - 1),
      ),
    );

// ---------------------------------------------------------------------------
// iMessage (the Workflows section)
// ---------------------------------------------------------------------------

const SF_STACK =
  '-apple-system, BlinkMacSystemFont, "SF Pro Display", "SF Pro Text", "Helvetica Neue", Helvetica, Arial, sans-serif';

const IMESSAGE_GRADIENT = "linear-gradient(180deg, #309BFE 0%, #027BFF 100%)";
const IMESSAGE_THEM_BG = "#E9E9EB";
const IMESSAGE_TAIL_ME_COLOR = "#0E89FF";

export const IMessageDemo = <M>(
  h: H<M>,
  options: {
    readonly className: string;
    readonly messages: readonly ChatMessage[];
    readonly showComposer?: boolean;
  },
): View.Content<M, never> =>
  h.div
    .class(`flex h-full flex-col ${options.className}`)
    .style({
      background: "#ffffff",
      fontFamily: SF_STACK,
      color: "#000",
    })
    .children(
      h.div
        .class(
          "chat-demo-thread flex flex-1 flex-col overflow-y-auto px-3 pb-3",
        )
        .style({ scrollbarWidth: "none", gap: "8px" })
        .children(
          options.messages.map((message, index) =>
            CurvedBubble(h, {
              key: String(index),
              from: message.from,
              text: message.text,
              background:
                message.from === "me" ? IMESSAGE_GRADIENT : IMESSAGE_THEM_BG,
              tailColor:
                message.from === "me"
                  ? IMESSAGE_TAIL_ME_COLOR
                  : IMESSAGE_THEM_BG,
              color: message.from === "me" ? "#fff" : "#000",
            }),
          ),
        ),
      options.showComposer === false
        ? null
        : h.div
            .class("flex shrink-0 items-end gap-2 px-2 pt-2 pb-1")
            .style({ background: "#ffffff" })
            .children(
              h.button
                .attr("type", "button")
                .attr("aria-label", "More")
                .class(
                  "chat-demo-tap size-7.5 flex shrink-0 cursor-pointer items-center justify-center rounded-full transition-[filter,background] duration-150 hover:brightness-95 active:brightness-90",
                )
                .style({ background: "#E9E9EB", color: "rgba(60,60,67,0.7)" })
                .children(
                  h.svg
                    .attr("width", "14")
                    .attr("height", "14")
                    .attr("viewBox", "0 0 14 14")
                    .attr("aria-hidden", "true")
                    .children(
                      h.path
                        .attr("d", "M7 1v12M1 7h12")
                        .attr("stroke", "currentColor")
                        .attr("stroke-width", "1.6")
                        .attr("stroke-linecap", "round"),
                    ),
                ),
              h.div
                .class("flex flex-1 items-center justify-between")
                .style({
                  border: "1px solid rgba(60,60,67,0.18)",
                  borderRadius: "18px",
                  padding: "0 4px 0 19px",
                  background: "#fff",
                  minHeight: "32px",
                })
                .children(
                  h.input
                    .attr("type", "text")
                    .attr("aria-label", "Message")
                    .attr("placeholder", "iMessage")
                    .attr("value", "")
                    .class(
                      "chat-demo-input min-w-0 flex-1 self-stretch border-0 bg-transparent p-0 outline-none placeholder:text-[rgba(60,60,67,0.5)]",
                    )
                    .style({
                      fontSize: "15px",
                      color: "#000",
                      letterSpacing: "-0.01em",
                      fontFamily: "inherit",
                    }),
                  h.button
                    .attr("type", "button")
                    .attr("aria-label", "Audio")
                    .class(
                      "chat-demo-tap size-6 ml-2 flex cursor-pointer items-center justify-center rounded-full transition-colors hover:bg-black/[0.06]",
                    )
                    .style({ color: "rgba(60,60,67,0.7)" })
                    .children(
                      h.svg
                        .attr("width", "16")
                        .attr("height", "16")
                        .attr("viewBox", "0 0 16 16")
                        .attr("aria-hidden", "true")
                        .children(
                          h.path
                            .attr(
                              "d",
                              "M8 1.5a2 2 0 0 0-2 2v4a2 2 0 0 0 4 0v-4a2 2 0 0 0-2-2Zm4 6a4 4 0 0 1-8 0H3a5 5 0 0 0 4.5 5V14h1v-1.5A5 5 0 0 0 13 7.5h-1Z",
                            )
                            .attr("fill", "currentColor"),
                        ),
                    ),
                ),
            ),
    );

// ---------------------------------------------------------------------------
// WhatsApp (RunsYourDay tile and the bots showcase)
// ---------------------------------------------------------------------------

export const WhatsAppDemo = <M>(
  h: H<M>,
  options: {
    readonly className?: string;
    readonly title?: string;
    readonly messages: readonly ChatMessage[];
    readonly composerPlaceholder?: string;
    readonly showHeader?: boolean;
  },
): View.Content<M, never> => {
  const title = options.title ?? "GAIA";
  const placeholder = options.composerPlaceholder ?? "Message";
  const metaColor = "rgba(0,0,0,0.45)";

  return h.div
    .class(`flex h-full flex-col ${options.className ?? ""}`)
    .style({ background: "#EFEFF4", fontFamily: SF_STACK, color: "#060606" })
    .children(
      options.showHeader === false
        ? null
        : h.div
            .class("flex shrink-0 flex-col")
            .style({ background: "#F6F6F6" })
            .children(
              h.div
                .class("grid items-center")
                .style({
                  gridTemplateColumns: "1fr auto 1fr",
                  padding: "6px 12px 8px",
                  gap: "8px",
                })
                .children(
                  h.div
                    .class("flex items-center")
                    .style({ color: "#007AFF" })
                    .children(
                      h.svg
                        .attr("width", "12")
                        .attr("height", "20")
                        .attr("viewBox", "0 0 12 20")
                        .attr("aria-hidden", "true")
                        .attr("fill", "none")
                        .children(
                          h.path
                            .attr("d", "M10 2 2 10l8 8")
                            .attr("stroke", "#007AFF")
                            .attr("stroke-width", "2.4")
                            .attr("stroke-linecap", "round")
                            .attr("stroke-linejoin", "round"),
                        ),
                    ),
                  h.div
                    .class("flex flex-col items-center")
                    .style({ minWidth: "0" })
                    .children(
                      h.div
                        .class("overflow-hidden rounded-full")
                        .style({
                          width: "32px",
                          height: "32px",
                        })
                        .children(
                          h.img
                            .attr("src", "/images/logos/macos.webp")
                            .attr("alt", "")
                            .attr("width", "32")
                            .attr("height", "32")
                            .attr("sizes", "32px")
                            .style({
                              width: "32px",
                              height: "32px",
                              objectFit: "cover",
                            }),
                        ),
                      h.span
                        .style({
                          fontSize: "12px",
                          marginTop: "2px",
                          color: "#060606",
                          letterSpacing: "-0.01em",
                          maxWidth: "140px",
                          overflow: "hidden",
                          textOverflow: "ellipsis",
                          whiteSpace: "nowrap",
                        })
                        .children(title),
                    ),
                  h.div
                    .class("flex items-center justify-end")
                    .style({ color: "#007AFF" })
                    .children(
                      h.svg
                        .attr("width", "22")
                        .attr("height", "14")
                        .attr("viewBox", "0 0 22 14")
                        .attr("aria-hidden", "true")
                        .attr("fill", "none")
                        .children(
                          h.rect
                            .attr("x", "0.5")
                            .attr("y", "0.5")
                            .attr("width", "15")
                            .attr("height", "13")
                            .attr("rx", "3")
                            .attr("stroke", "#007AFF"),
                          h.path
                            .attr("d", "M16 4l5 -3v12l-5 -3z")
                            .attr("fill", "#007AFF")
                            .attr("stroke", "#007AFF")
                            .attr("stroke-width", "0.5")
                            .attr("stroke-linejoin", "round"),
                        ),
                    ),
                ),
              h.div.style({
                height: "0.5px",
                background: "rgba(60,60,67,0.18)",
              }),
            ),
      h.div
        .class(
          "chat-demo-thread flex flex-1 flex-col overflow-y-auto px-3 pb-3",
        )
        .style({
          scrollbarWidth: "none",
          gap: "8px",
          backgroundColor: "#EFEFF4",
          backgroundImage: 'url("/whatsapp-doodle.webp")',
          backgroundRepeat: "repeat",
          backgroundSize: "404px auto",
          paddingTop: "8px",
        })
        .children(
          options.messages.map((message, index) =>
            ThreadGroup(h, {
              key: String(index),
              from: message.from,
              items: [message],
              bubble: (item) =>
                CurvedBubble(h, {
                  from: item.from,
                  text: item.text,
                  background: item.from === "me" ? "#DCF7C5" : "#FFFFFF",
                  tailColor: item.from === "me" ? "#DCF7C5" : "#FFFFFF",
                  color: "#060606",
                  meta: bubbleMeta(h, {
                    time: item.time,
                    color: metaColor,
                    display: "inline-flex",
                    status: item.status,
                  }),
                }),
            }),
          ),
        ),
      h.div
        .class("flex shrink-0 items-center gap-2 px-2 pt-2 pb-1.5")
        .style({ background: "#F6F6F6" })
        .children(
          h.button
            .attr("type", "button")
            .attr("aria-label", "Camera")
            .class(
              "chat-demo-tap size-8 flex cursor-pointer items-center justify-center rounded-full transition-colors hover:bg-black/[0.06]",
            )
            .style({ color: "#3C3C43" })
            .children(
              h.svg
                .attr("width", "22")
                .attr("height", "22")
                .attr("viewBox", "0 0 24 24")
                .attr("aria-hidden", "true")
                .attr("fill", "none")
                .attr("stroke", "currentColor")
                .attr("stroke-width", "2")
                .attr("stroke-linecap", "round")
                .attr("stroke-linejoin", "round")
                .children(
                  h.path.attr(
                    "d",
                    "M2 8.37722C2 8.0269 2 7.85174 2.01462 7.70421C2.1556 6.28127 3.28127 5.1556 4.70421 5.01462C4.85174 5 5.03636 5 5.40558 5C5.54785 5 5.61899 5 5.67939 4.99634C6.45061 4.94963 7.12595 4.46288 7.41414 3.746C7.43671 3.68986 7.45781 3.62657 7.5 3.5C7.54219 3.37343 7.56329 3.31014 7.58586 3.254C7.87405 2.53712 8.54939 2.05037 9.32061 2.00366C9.38101 2 9.44772 2 9.58114 2H14.4189C14.5523 2 14.619 2 14.6794 2.00366C15.4506 2.05037 16.126 2.53712 16.4141 3.254C16.4367 3.31014 16.4578 3.37343 16.5 3.5C16.5422 3.62657 16.5633 3.68986 16.5859 3.746C16.874 4.46288 17.5494 4.94963 18.3206 4.99634C18.381 5 18.4521 5 18.5944 5C18.9636 5 19.1483 5 19.2958 5.01462C20.7187 5.1556 21.8444 6.28127 21.9854 7.70421C22 7.85174 22 8.0269 22 8.37722V16.2C22 17.8802 22 18.7202 21.673 19.362C21.3854 19.9265 20.9265 20.3854 20.362 20.673C19.7202 21 18.8802 21 17.2 21H6.8C5.11984 21 4.27976 21 3.63803 20.673C3.07354 20.3854 2.6146 19.9265 2.32698 19.362C2 18.7202 2 17.8802 2 16.2V8.37722Z",
                  ),
                  h.path.attr(
                    "d",
                    "M12 16.5C14.2091 16.5 16 14.7091 16 12.5C16 10.2909 14.2091 8.5 12 8.5C9.79086 8.5 8 10.2909 8 12.5C8 14.7091 9.79086 16.5 12 16.5Z",
                  ),
                ),
            ),
          h.div
            .class("flex flex-1 items-center justify-between gap-2")
            .style({
              background: "#FFFFFF",
              border: "0.5px solid #8E8E93",
              borderRadius: "16px",
              padding: "0 6px 0 17px",
              height: "32px",
              color: "#8E8E93",
            })
            .children(
              h.input
                .attr("type", "text")
                .attr("aria-label", "Message")
                .attr("placeholder", placeholder)
                .attr("value", "")
                .class(
                  "chat-demo-input min-w-0 flex-1 self-stretch border-0 bg-transparent p-0 outline-none placeholder:text-[#8E8E93]",
                )
                .style({
                  fontSize: "15px",
                  color: "#000",
                  letterSpacing: "-0.01em",
                  fontFamily: "inherit",
                }),
              h.button
                .attr("type", "button")
                .attr("aria-label", "Emoji")
                .class(
                  "chat-demo-tap size-6 flex shrink-0 cursor-pointer items-center justify-center rounded-full transition-colors hover:bg-black/[0.06]",
                )
                .style({ color: "#8E8E93" })
                .children(
                  h.svg
                    .attr("width", "18")
                    .attr("height", "18")
                    .attr("viewBox", "0 0 24 24")
                    .attr("aria-hidden", "true")
                    .attr("fill", "none")
                    .attr("stroke", "currentColor")
                    .attr("stroke-width", "2")
                    .attr("stroke-linecap", "round")
                    .attr("stroke-linejoin", "round")
                    .children(
                      h.circle
                        .attr("cx", "12")
                        .attr("cy", "12")
                        .attr("r", "10"),
                      h.path.attr("d", "M8 14s1.5 2 4 2 4-2 4-2"),
                      h.line
                        .attr("x1", "9")
                        .attr("x2", "9.01")
                        .attr("y1", "9")
                        .attr("y2", "9"),
                      h.line
                        .attr("x1", "15")
                        .attr("x2", "15.01")
                        .attr("y1", "9")
                        .attr("y2", "9"),
                    ),
                ),
            ),
          h.button
            .attr("type", "button")
            .attr("aria-label", "Voice message")
            .class(
              "chat-demo-tap size-8 flex cursor-pointer items-center justify-center rounded-full transition-colors hover:bg-black/[0.06]",
            )
            .style({ color: "#3C3C43" })
            .children(MicIcon(h, 22)),
        ),
    );
};

const MicIcon = <M>(h: H<M>, size: number): View.Content<M, never> =>
  h.svg
    .attr("width", String(size))
    .attr("height", String(size))
    .attr("viewBox", "0 0 24 24")
    .attr("aria-hidden", "true")
    .attr("fill", "none")
    .attr("stroke", "currentColor")
    .attr("stroke-width", "2")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round")
    .children(
      h.path.attr(
        "d",
        "M19 10V12C19 15.87 15.87 19 12 19M5 10V12C5 15.87 8.13 19 12 19M12 19V22M8 22H16M12 15C10.34 15 9 13.66 9 12V5C9 3.34 10.34 2 12 2C13.66 2 15 3.34 15 5V12C15 13.66 13.66 15 12 15Z",
      ),
    );

// ---------------------------------------------------------------------------
// Telegram (the Memory section)
// ---------------------------------------------------------------------------

export const TelegramDemo = <M>(
  h: H<M>,
  options: {
    readonly className?: string;
    readonly title?: string;
    readonly subtitle?: string;
    readonly messages: readonly ChatMessage[];
    readonly composerPlaceholder?: string;
  },
): View.Content<M, never> => {
  const title = options.title ?? "GAIA";
  const subtitle = options.subtitle ?? "last seen recently";
  const placeholder = options.composerPlaceholder ?? "Message";

  return h.div
    .class(`flex h-full flex-col ${options.className ?? ""}`)
    .style({ fontFamily: SF_STACK, color: "#060606", background: "#F6F6F6" })
    .children(
      h.div
        .class("flex shrink-0 flex-col")
        .style({ background: "#F6F6F6" })
        .children(
          h.div
            .class("grid items-center")
            .style({
              gridTemplateColumns: "1fr auto 1fr",
              padding: "6px 12px 8px",
              gap: "8px",
            })
            .children(
              h.div
                .class("flex items-center")
                .style({ color: "#037EE5" })
                .children(
                  h.svg
                    .attr("width", "12")
                    .attr("height", "20")
                    .attr("viewBox", "0 0 12 20")
                    .attr("aria-hidden", "true")
                    .attr("fill", "none")
                    .children(
                      h.path
                        .attr("d", "M10 2 2 10l8 8")
                        .attr("stroke", "#037EE5")
                        .attr("stroke-width", "2.4")
                        .attr("stroke-linecap", "round")
                        .attr("stroke-linejoin", "round"),
                    ),
                  h.span
                    .style({
                      fontSize: "17px",
                      marginLeft: "8px",
                      letterSpacing: "-0.01em",
                    })
                    .children("Back"),
                ),
              h.div
                .class("flex flex-col items-center")
                .style({ minWidth: "0" })
                .children(
                  h.span
                    .style({
                      fontSize: "17px",
                      fontWeight: "600",
                      letterSpacing: "-0.01em",
                      color: "#060606",
                      maxWidth: "160px",
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                      whiteSpace: "nowrap",
                    })
                    .children(title),
                  h.span
                    .style({
                      fontSize: "12px",
                      color: "#858E99",
                      marginTop: "1px",
                    })
                    .children(subtitle),
                ),
              h.div
                .class("flex items-center justify-end")
                .style({ color: "#037EE5" })
                .children(
                  h.div
                    .class("overflow-hidden rounded-full")
                    .style({
                      width: "32px",
                      height: "32px",
                    })
                    .children(
                      h.img
                        .attr("src", "/images/logos/macos.webp")
                        .attr("alt", "")
                        .attr("width", "32")
                        .attr("height", "32")
                        .attr("sizes", "32px")
                        .style({
                          width: "32px",
                          height: "32px",
                          objectFit: "cover",
                        }),
                    ),
                ),
            ),
          h.div.style({ height: "0.5px", background: "rgba(60,60,67,0.18)" }),
        ),
      h.div
        .class(
          "chat-demo-thread flex flex-1 flex-col overflow-y-auto px-3 pb-3",
        )
        .style({
          scrollbarWidth: "none",
          gap: "8px",
          backgroundColor: "#2B78CD",
          backgroundImage:
            'linear-gradient(rgba(43,120,205,0.5), rgba(43,120,205,0.5)), url("/telegram-doodle.webp")',
          backgroundSize: "auto, 480px auto",
          backgroundRepeat: "repeat",
          paddingTop: "8px",
        })
        .children(
          options.messages.map((message, index) =>
            ThreadGroup(h, {
              key: String(index),
              from: message.from,
              items: [message],
              bubble: (item) =>
                CurvedBubble(h, {
                  from: item.from,
                  text: item.text,
                  background: item.from === "me" ? "#E1FEC6" : "#FFFFFF",
                  tailColor: item.from === "me" ? "#E1FEC6" : "#FFFFFF",
                  color: "#060606",
                  meta: bubbleMeta(h, {
                    time: item.time,
                    color: item.from === "me" ? "#3EAA3C" : "#858E99",
                    display: "inline-flex",
                  }),
                }),
            }),
          ),
        ),
      h.div
        .class("flex shrink-0 items-center gap-2 px-2 pt-2 pb-1.5")
        .style({ background: "#F6F6F6" })
        .children(
          h.button
            .attr("type", "button")
            .attr("aria-label", "Attach")
            .class(
              "chat-demo-tap size-7.5 flex cursor-pointer items-center justify-center rounded-full transition-colors hover:bg-black/[0.06]",
            )
            .style({ color: "#037EE5" })
            .children(
              h.svg
                .attr("width", "22")
                .attr("height", "22")
                .attr("viewBox", "0 0 24 24")
                .attr("aria-hidden", "true")
                .attr("fill", "none")
                .attr("stroke", "currentColor")
                .attr("stroke-width", "2")
                .attr("stroke-linecap", "round")
                .attr("stroke-linejoin", "round")
                .children(
                  h.path.attr(
                    "d",
                    "M21.15 10.9L12.14 19.92C10.09 21.97 6.76 21.97 4.71 19.92C2.66 17.86 2.66 14.54 4.71 12.49L13.73 3.47C15.09 2.11 17.31 2.11 18.68 3.47C20.04 4.84 20.04 7.06 18.68 8.42L10.02 17.09C9.33 17.77 8.22 17.77 7.54 17.09C6.86 16.4 6.86 15.3 7.54 14.61L15.14 7.01",
                  ),
                ),
            ),
          h.div
            .class("flex flex-1 items-center justify-between gap-2")
            .style({
              background: "#FFFFFF",
              border: "0.5px solid #D1D1D6",
              borderRadius: "16px",
              padding: "0 8px 0 19px",
              height: "32px",
              color: "#858E99",
            })
            .children(
              h.input
                .attr("type", "text")
                .attr("aria-label", "Message")
                .attr("placeholder", placeholder)
                .attr("value", "")
                .class(
                  "chat-demo-input min-w-0 flex-1 self-stretch border-0 bg-transparent p-0 outline-none placeholder:text-[#858E99]",
                )
                .style({
                  fontSize: "15px",
                  color: "#000",
                  letterSpacing: "-0.01em",
                  fontFamily: "inherit",
                }),
              h.button
                .attr("type", "button")
                .attr("aria-label", "Emoji")
                .class(
                  "chat-demo-tap size-6 flex shrink-0 cursor-pointer items-center justify-center rounded-full transition-colors hover:bg-black/[0.06]",
                )
                .style({ color: "#858E99" })
                .children(
                  h.svg
                    .attr("width", "18")
                    .attr("height", "18")
                    .attr("viewBox", "0 0 24 24")
                    .attr("aria-hidden", "true")
                    .attr("fill", "none")
                    .attr("stroke", "currentColor")
                    .attr("stroke-width", "2")
                    .attr("stroke-linecap", "round")
                    .attr("stroke-linejoin", "round")
                    .children(
                      h.circle
                        .attr("cx", "12")
                        .attr("cy", "12")
                        .attr("r", "10"),
                      h.path.attr("d", "M8 14s1.5 2 4 2 4-2 4-2"),
                      h.line
                        .attr("x1", "9")
                        .attr("x2", "9.01")
                        .attr("y1", "9")
                        .attr("y2", "9"),
                      h.line
                        .attr("x1", "15")
                        .attr("x2", "15.01")
                        .attr("y1", "9")
                        .attr("y2", "9"),
                    ),
                ),
            ),
          h.button
            .attr("type", "button")
            .attr("aria-label", "Voice")
            .class(
              "chat-demo-tap size-7.5 flex cursor-pointer items-center justify-center rounded-full transition-colors hover:bg-black/[0.06]",
            )
            .style({ color: "#037EE5" })
            .children(MicIcon(h, 22)),
        ),
    );
};

// ---------------------------------------------------------------------------
// iPhone mockup
// ---------------------------------------------------------------------------

const StatusCellularIcon = <M>(
  h: H<M>,
  color: string,
): View.Content<M, never> =>
  h.svg
    .attr("width", "18")
    .attr("height", "12")
    .attr("viewBox", "185 211 139 88")
    .attr("fill", color)
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("aria-hidden", "true")
    .children(
      h.path
        .attr("fill-rule", "evenodd")
        .attr("clip-rule", "evenodd")
        .attr(
          "d",
          "M323.798 219.308C323.798 214.759 320.366 211.072 316.133 211.072H308.468C304.235 211.072 300.803 214.759 300.803 219.308V290.692C300.803 295.241 304.235 298.928 308.468 298.928H316.133C320.366 298.928 323.798 295.241 323.798 290.692V219.308ZM270.378 228.643H278.042C282.276 228.643 285.707 232.419 285.707 237.077V290.494C285.707 295.152 282.276 298.928 278.042 298.928H270.378C266.144 298.928 262.713 295.152 262.713 290.494V237.077C262.713 232.419 266.144 228.643 270.378 228.643ZM239.25 247.679H231.585C227.352 247.679 223.921 251.503 223.921 256.22V290.387C223.921 295.104 227.352 298.928 231.585 298.928H239.25C243.483 298.928 246.915 295.104 246.915 290.387V256.22C246.915 251.503 243.483 247.679 239.25 247.679ZM201.16 265.25H193.495C189.262 265.25 185.83 269.02 185.83 273.67V290.509C185.83 295.159 189.262 298.928 193.495 298.928H201.16C205.393 298.928 208.825 295.159 208.825 290.509V273.67C208.825 269.02 205.393 265.25 201.16 265.25Z",
        ),
    );

const StatusWifiIcon = <M>(h: H<M>, color: string): View.Content<M, never> =>
  h.svg
    .attr("width", "17")
    .attr("height", "12")
    .attr("viewBox", "370 207 132 95")
    .attr("fill", color)
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("aria-hidden", "true")
    .children(
      h.path
        .attr("fill-rule", "evenodd")
        .attr("clip-rule", "evenodd")
        .attr(
          "d",
          "M435.69 228.428C453.562 228.429 470.75 235.054 483.703 246.936C484.678 247.853 486.237 247.842 487.198 246.91L496.521 237.831C497.008 237.359 497.279 236.718 497.275 236.052C497.271 235.386 496.992 234.75 496.5 234.282C462.504 202.847 408.871 202.847 374.875 234.282C374.382 234.749 374.103 235.386 374.098 236.052C374.094 236.718 374.364 237.358 374.851 237.831L384.177 246.91C385.137 247.843 386.697 247.855 387.672 246.936C400.626 235.054 417.816 228.428 435.69 228.428ZM435.666 258.754C445.419 258.753 454.825 262.431 462.054 269.071C463.032 270.014 464.573 269.993 465.526 269.025L474.776 259.545C475.263 259.048 475.533 258.373 475.526 257.672C475.519 256.971 475.236 256.302 474.739 255.815C452.723 235.042 418.628 235.042 396.612 255.815C396.114 256.302 395.831 256.971 395.824 257.673C395.818 258.374 396.089 259.048 396.577 259.545L405.824 269.025C406.778 269.993 408.318 270.014 409.296 269.071C416.521 262.435 425.919 258.758 435.666 258.754ZM453.806 278.828C453.82 279.585 453.553 280.315 453.07 280.845L437.429 298.484C436.97 299.003 436.345 299.294 435.693 299.294C435.041 299.294 434.415 299.003 433.957 298.484L418.313 280.845C417.83 280.314 417.564 279.584 417.578 278.827C417.593 278.07 417.886 277.353 418.389 276.846C428.378 267.404 443.008 267.404 452.997 276.846C453.499 277.354 453.792 278.071 453.806 278.828Z",
        ),
    );

const StatusBatteryIcon = <M>(h: H<M>, color: string): View.Content<M, never> =>
  h.svg
    .attr("width", "27")
    .attr("height", "13")
    .attr("viewBox", "547 204 197 101")
    .attr("fill", "none")
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("aria-hidden", "true")
    .children(
      h.rect
        .attr("x", "550")
        .attr("y", "207.2")
        .attr("width", "174.4")
        .attr("height", "95")
        .attr("rx", "28.7432")
        .attr("ry", "28.7432")
        .attr("fill", "none")
        .attr("stroke", color)
        .attr("stroke-opacity", "0.45")
        .attr("stroke-width", "5"),
      h.rect
        .attr("x", "729")
        .attr("y", "243.9")
        .attr("width", "11.5")
        .attr("height", "21.6")
        .attr("rx", "4")
        .attr("ry", "4")
        .attr("fill", color)
        .attr("fill-opacity", "0.45"),
      h.rect
        .attr("x", "559")
        .attr("y", "216")
        .attr("width", String(156 * 0.8))
        .attr("height", "78")
        .attr("rx", "20")
        .attr("ry", "20")
        .attr("fill", color),
    );

/**
 * `IPhoneMockup` with the WhatsApp phone's config: `screenBackground` is
 * `#F6F6F6`, so the auto tone resolves to dark status-bar icons and a dark
 * home indicator.
 */
export const WhatsAppPhone = <M>(
  h: H<M>,
  chat: View.Content<M, never>,
): View.Content<M, never> =>
  h.div
    .class(
      "relative inline-block scale-[0.75] origin-top rounded-[56px] bg-black p-[10px] shadow-[0_50px_100px_-20px_rgba(0,0,0,0.35),0_30px_60px_-30px_rgba(0,0,0,0.4),inset_0_0_0_1px_rgba(255,255,255,0.04)] sm:scale-[1.1] sm:origin-top",
    )
    .style({ width: "390px", maxWidth: "100%", aspectRatio: "390 / 815" })
    .attr("aria-label", "iPhone mockup")
    .attr("role", "img")
    .children(
      h.div
        .attr("aria-hidden", "true")
        .class("pointer-events-none absolute inset-0 rounded-[56px]")
        .style({
          background:
            "linear-gradient(135deg, rgba(255,255,255,0.06) 0%, rgba(255,255,255,0) 30%, rgba(255,255,255,0) 70%, rgba(255,255,255,0.04) 100%)",
        }),
      h.span
        .attr("aria-hidden", "true")
        .class("absolute rounded-l-[2px]")
        .style({
          left: "-2px",
          top: "105px",
          width: "4px",
          height: "32px",
          background: "linear-gradient(90deg, #1a1d22 0%, #0a0c10 100%)",
        }),
      h.span
        .attr("aria-hidden", "true")
        .class("absolute rounded-l-[2px]")
        .style({
          left: "-2px",
          top: "175px",
          width: "4px",
          height: "60px",
          background: "linear-gradient(90deg, #1a1d22 0%, #0a0c10 100%)",
        }),
      h.span
        .attr("aria-hidden", "true")
        .class("absolute rounded-l-[2px]")
        .style({
          left: "-2px",
          top: "250px",
          width: "4px",
          height: "60px",
          background: "linear-gradient(90deg, #1a1d22 0%, #0a0c10 100%)",
        }),
      h.span
        .attr("aria-hidden", "true")
        .class("absolute rounded-r-[2px]")
        .style({
          right: "-2px",
          top: "200px",
          width: "4px",
          height: "96px",
          background: "linear-gradient(270deg, #1a1d22 0%, #0a0c10 100%)",
        }),
      h.div
        .class(
          "relative flex h-full w-full flex-col overflow-hidden rounded-[46px]",
        )
        .style({ background: "#F6F6F6" })
        .children(
          h.div
            .attr("aria-hidden", "true")
            .class(
              "absolute top-[12px] left-1/2 z-20 -translate-x-1/2 rounded-full bg-black",
            )
            .style({
              width: "96px",
              height: "28px",
              boxShadow:
                "inset 0 0 0 0.5px rgba(255,255,255,0.06), 0 1px 2px rgba(0,0,0,0.3)",
            })
            .children(
              h.div
                .class(
                  "absolute top-1/2 right-[9px] -translate-y-1/2 rounded-full",
                )
                .style({
                  width: "8px",
                  height: "8px",
                  background:
                    "radial-gradient(circle at 30% 30%, #2a2f3a 0%, #0b0e14 60%, #000 100%)",
                  boxShadow: "inset 0 0 0 0.5px rgba(255,255,255,0.08)",
                })
                .children(
                  h.span
                    .class("absolute top-[2px] left-[2px] rounded-full")
                    .style({
                      width: "2px",
                      height: "2px",
                      background: "rgba(120,200,255,0.55)",
                    }),
                ),
            ),
          h.div
            .class("relative z-10 flex shrink-0 items-center justify-between")
            .style({ height: "54px", padding: "0 26px" })
            .children(
              h.span
                .style({
                  width: "80px",
                  fontSize: "17px",
                  lineHeight: "1",
                  fontWeight: "600",
                  letterSpacing: "-0.01em",
                  color: "#000000",
                  fontFamily:
                    '-apple-system, BlinkMacSystemFont, "SF Pro Display", "SF Pro Text", "Helvetica Neue", Helvetica, Arial, sans-serif',
                })
                .children("9:41"),
              h.div
                .class("flex items-center justify-end")
                .style({ width: "80px", gap: "5px", color: "#000000" })
                .children(
                  StatusCellularIcon(h, "#000000"),
                  StatusWifiIcon(h, "#000000"),
                  StatusBatteryIcon(h, "#000000"),
                ),
            ),
          h.div
            .class("relative z-0 flex min-h-0 flex-1 flex-col")
            .style({ paddingBottom: "22px" })
            .children(
              h.div
                .class("flex h-full flex-col")
                .style({ opacity: "1", transform: "none" })
                .children(chat),
            ),
          h.div
            .attr("aria-hidden", "true")
            .class(
              "pointer-events-none absolute bottom-[8px] left-1/2 z-30 -translate-x-1/2 rounded-full",
            )
            .style({
              width: "134px",
              height: "5px",
              background: "rgba(0,0,0,0.85)",
            }),
        ),
    );

// ---------------------------------------------------------------------------
// The home demo window (hero)
// ---------------------------------------------------------------------------

const NAV_ITEMS = [
  { label: "Tasks", glyph: "CheckListIcon" as const },
  { label: "Integrations", glyph: "ConnectIcon" as const },
  { label: "Workflows", glyph: "ZapIcon" as const },
  { label: "Chats", glyph: "MessageMultiple02Icon" as const },
];

const CHAT_GROUPS = [
  {
    group: "Today",
    tabs: [
      { label: "HN + email digest", active: true },
      { label: "Plan my week", active: false },
    ],
  },
  {
    group: "Yesterday",
    tabs: [
      { label: "Summarize inbox", active: false },
      { label: "Draft investor update", active: false },
    ],
  },
  {
    group: "Last 30 days",
    tabs: [
      { label: "Book flight tickets", active: false },
      { label: "Weekly retrospective", active: false },
      { label: "Research competitors", active: false },
    ],
  },
];

const SIDEBAR_BUTTON =
  "flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-sm transition-colors";
const SIDEBAR_NAV_ICON = "flex w-4.25 min-w-4.25 items-center justify-center";
const CHAT_TAB_BUTTON =
  "z-0 group relative inline-flex items-center box-border appearance-none select-none whitespace-nowrap subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 min-w-16 h-8 gap-2 rounded-small [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none w-full justify-start px-2 text-sm font-light";

const AccordionItem = <M>(
  h: H<M>,
  group: string,
  tabs: readonly { readonly label: string; readonly active: boolean }[],
): View.Content<M, never> =>
  h.div
    .key(group)
    .class(
      "my-1 flex min-h-fit w-full flex-col items-start justify-start overflow-hidden border-none border-b py-1",
    )
    .attr("data-orientation", "vertical")
    .attr("data-state", "open")
    .children(
      h.h3
        .class("flex w-full")
        .attr("data-orientation", "vertical")
        .attr("data-state", "open")
        .children(
          h.button
            .attr("type", "button")
            .attr("data-state", "open")
            .attr("data-orientation", "vertical")
            .attr("aria-expanded", "true")
            .attr("aria-controls", `demo-accordion-${group}`)
            .attr("id", `demo-accordion-trigger-${group}`)
            .class(
              "flex flex-1 cursor-pointer items-center justify-between py-4 transition-all [&[data-state=open]>svg]:rotate-0 min-h-7 w-full px-2 pb-1 pt-0 text-xs font-normal text-zinc-600 hover:text-zinc-600 hover:no-underline",
            )
            .children(
              group,
              h.svg
                .attr("xmlns", "http://www.w3.org/2000/svg")
                .attr("width", "24")
                .attr("height", "24")
                .attr("viewBox", "0 0 24 24")
                .attr("fill", "none")
                .attr("stroke", "currentColor")
                .attr("stroke-width", "2")
                .attr("stroke-linecap", "round")
                .attr("stroke-linejoin", "round")
                .class(
                  "h-4 w-4 shrink-0 rotate-180 transition-transform duration-200",
                )
                .children(
                  h.el("title").children("Chevron Down"),
                  h.path.attr("d", "m6 9 6 6 6-6"),
                ),
            ),
        ),
      h.div
        .class(
          "w-full overflow-hidden text-sm transition-all data-[state=closed]:animate-accordion-up data-[state=open]:animate-accordion-down",
        )
        .attr("data-state", "open")
        .attr("data-orientation", "vertical")
        .attr("role", "region")
        .attr("aria-labelledby", `demo-accordion-trigger-${group}`)
        .attr("id", `demo-accordion-${group}`)
        .children(
          h.div.class("pt-0 pb-4 w-full p-0!").children(
            h.div.class("flex w-full flex-col gap-1").children(
              tabs.map((tab) =>
                h.div
                  .key(tab.label)
                  .class("relative z-0 flex")
                  .children(
                    h.button
                      .attr("type", "button")
                      .class(
                        `${CHAT_TAB_BUTTON} ${tab.active ? "text-zinc-300 bg-default/40" : "text-zinc-400 hover:text-zinc-300 bg-transparent"}`,
                      )
                      .children(h.span.class("truncate").children(tab.label)),
                    h.div.class("absolute right-0").children(
                      h.button
                        .attr("type", "button")
                        .attr("aria-label", "Chat options")
                        .class(
                          "flex h-8 w-8 shrink-0 items-center justify-center rounded-md text-zinc-400 hover:bg-zinc-700 hover:text-white",
                        )
                        .children(
                          HomeGlyph(
                            h,
                            "MoreVerticalIcon",
                            16,
                            "transition-all opacity-0",
                          ),
                        ),
                    ),
                  ),
              ),
            ),
          ),
        ),
    );

export const DemoWindow = <M>(
  h: H<M>,
  options: { readonly useCaseLabels: readonly string[] },
): View.Content<M, never> =>
  h.div.class("relative flex w-full flex-col items-center").children(
    h.div
      .class(
        "overflow-hidden rounded-3xl h-[600px] sm:h-[720px] w-[95vw] sm:w-[85vw] transition-[opacity,transform] duration-500 ease-out opacity-100 translate-y-0 scale-100",
      )
      .attr("style", "--color-primary-bg:#111111")
      .children(
        h.div
          .class("flex h-9 shrink-0 items-center gap-1.5 px-4")
          .attr("style", "background-color:#1a1a1a")
          .children(
            h.div.class(
              "h-3 w-3 cursor-pointer rounded-full bg-zinc-700 transition-colors hover:bg-red-500",
            ),
            h.div.class(
              "h-3 w-3 cursor-pointer rounded-full bg-zinc-700 transition-colors hover:bg-yellow-400",
            ),
            h.div.class(
              "h-3 w-3 cursor-pointer rounded-full bg-zinc-700 transition-colors hover:bg-green-500",
            ),
            h.div
              .class("flex justify-center flex-1")
              .children(
                h.a
                  .class(
                    "ml-4 w-fit py-1.5 text-center text-xs text-zinc-500 hover:text-primary",
                  )
                  .attr("target", "_blank")
                  .attr("rel", "noopener noreferrer")
                  .attr("href", "https://heygaia.io")
                  .children("GAIA: heygaia.io"),
              ),
          ),
        h.div
          .class("flex h-full")
          .attr("style", "height:calc(100% - 36px)")
          .children(
            h.div
              .class(
                "relative flex shrink-0 flex-col overflow-hidden backdrop-blur-2xl w-0 opacity-0 lg:w-60 lg:opacity-100",
              )
              .attr("style", "background-color:#1a1a1abb")
              .children(
                h.div
                  .class("flex h-full w-60 flex-col")
                  .attr("style", "width:240px")
                  .children(
                    h.div.class("flex items-center px-2 py-2").children(
                      h.a
                        .attr("href", "/")
                        .class(
                          "z-0 group relative justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 min-w-16 h-8 text-tiny rounded-medium [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none bg-transparent text-default-foreground data-[hover=true]:bg-default/40 group flex items-center gap-2 px-1",
                        )
                        .children(
                          h.div
                            .class(
                              "transition-transform duration-200 hover:scale-[1.02]",
                            )
                            .children(
                              h.img
                                .attr(
                                  "src",
                                  "/images/logos/text_w_logo_white.webp",
                                )
                                .attr("alt", "GAIA Logo")
                                .attr("width", "80")
                                .attr("height", "24")
                                .attr("class", "object-contain"),
                            ),
                        ),
                    ),
                    h.div
                      .class("flex flex-1 flex-col overflow-hidden px-2")
                      .children(
                        h.div.class("space-y-1 overflow-hidden").children(
                          h.div.class("flex w-full flex-col gap-0.5").children(
                            NAV_ITEMS.map((item) => {
                              const active = item.label === "Chats";
                              return h.button
                                .key(item.label)
                                .attr("type", "button")
                                .class(
                                  `${SIDEBAR_BUTTON} ${active ? "bg-zinc-800 text-zinc-300" : "text-zinc-400 hover:bg-zinc-800/50 hover:text-zinc-300"} cursor-pointer`,
                                )
                                .children(
                                  h.div
                                    .class(SIDEBAR_NAV_ICON)
                                    .children(HomeGlyph(h, item.glyph, 18)),
                                  h.span
                                    .class(
                                      "w-[calc(100%-45px)] max-w-50 truncate text-left",
                                    )
                                    .children(item.label),
                                );
                            }),
                          ),
                          h.div.class("flex w-full justify-center").children(
                            h.button
                              .attr("type", "button")
                              .class(
                                "z-0 group relative items-center box-border appearance-none select-none whitespace-nowrap subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 px-3 min-w-16 h-8 gap-2 rounded-small w-full [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none bg-primary/20 data-[hover=true]:opacity-hover mb-4 mt-1 flex justify-start text-sm font-medium text-primary",
                              )
                              .children(
                                HomeGlyph(h, "BubbleChatAddIcon", 18),
                                "New Chat",
                              ),
                          ),
                        ),
                        h.div.class("flex-1 overflow-y-auto").children(
                          h.div
                            .class("w-full p-0")
                            .attr("data-orientation", "vertical")
                            .children(
                              CHAT_GROUPS.map(({ group, tabs }) =>
                                AccordionItem(h, group, tabs),
                              ),
                            ),
                        ),
                      ),
                    h.div.class("p-2 px-3 pb-3").children(
                      h.button
                        .attr("type", "button")
                        .class(
                          "flex w-full items-center justify-between gap-3 rounded-2xl bg-transparent px-2 py-1 transition-colors hover:bg-zinc-800 cursor-pointer",
                        )
                        .children(
                          h.div
                            .class("flex items-center gap-2.5")
                            .children(
                              h.span
                                .attr("data-slot", "avatar")
                                .class(
                                  "relative flex size-7 shrink-0 overflow-hidden rounded-full bg-black",
                                )
                                .children(
                                  h.img
                                    .attr("data-slot", "avatar-image")
                                    .attr(
                                      "src",
                                      "https://avatars.githubusercontent.com/u/64796509?v=3&s=56",
                                    )
                                    .attr("alt", "")
                                    .class("aspect-square size-full"),
                                ),
                              h.div
                                .class("flex flex-col items-start space-y-1")
                                .children(
                                  h.span
                                    .class("text-sm font-medium text-zinc-200")
                                    .children("Aryan Randeriya"),
                                  h.span
                                    .class("text-xs text-zinc-400")
                                    .children("GAIA Pro"),
                                ),
                            ),
                          h.svg
                            .attr("xmlns", "http://www.w3.org/2000/svg")
                            .attr("viewBox", "0 0 24 24")
                            .attr("fill", "none")
                            .attr("stroke", "currentColor")
                            .attr("stroke-width", "2")
                            .attr("stroke-linecap", "round")
                            .attr("stroke-linejoin", "round")
                            .class("shrink-0 text-zinc-500")
                            .attr("width", "16")
                            .attr("height", "16")
                            .children(
                              h.el("title").children("Chevrons up down"),
                              h.path.attr("d", "m7 15 5 5 5-5"),
                              h.path.attr("d", "m7 9 5-5 5 5"),
                            ),
                        ),
                    ),
                  ),
              ),
            h.div
              .class("relative flex min-w-0 flex-1 flex-col")
              .attr("style", "background-color:#111111")
              .children(
                h.div
                  .class("flex h-11 shrink-0 items-center justify-between px-3")
                  .children(
                    h.div.class("flex items-center gap-1").children(
                      h.button
                        .attr("type", "button")
                        .attr("aria-label", "Toggle sidebar")
                        .class(
                          "flex h-8 w-8 cursor-pointer items-center justify-center rounded-lg text-zinc-400 transition-colors hover:text-primary",
                        )
                        .children(
                          HomeGlyph(h, "SidebarLeft01Icon", 20, "h-5 w-5"),
                        ),
                    ),
                    h.div.class("flex items-center").children(
                      [
                        { glyph: "SearchIcon" as const, label: "Search" },
                        { glyph: "PinIcon" as const, label: "Pins" },
                        {
                          glyph: "BubbleChatAddIcon" as const,
                          label: "New Chat",
                        },
                      ].map(({ glyph, label }) =>
                        h.button
                          .key(label)
                          .attr("type", "button")
                          .attr("aria-label", label)
                          .class(
                            "flex h-8 w-8 cursor-pointer items-center justify-center rounded-lg text-zinc-400 transition-colors hover:text-primary",
                          )
                          .children(HomeGlyph(h, glyph, 20, "h-5 w-5")),
                      ),
                      h.button
                        .attr("type", "button")
                        .attr("aria-label", "Notifications")
                        .class(
                          "relative flex h-8 w-8 items-center justify-center rounded-lg text-zinc-400 transition-colors hover:text-primary",
                        )
                        .children(
                          HomeGlyph(h, "NotificationIcon", 20, "h-5 w-5"),
                          h.span.class(
                            "absolute right-1.5 top-1.5 h-1.5 w-1.5 rounded-full bg-primary",
                          ),
                        ),
                    ),
                  ),
                h.div
                  .class("flex-1 overflow-y-auto px-4 py-3")
                  .children(h.div.class("mx-auto w-full max-w-2xl")),
                h.div
                  .class("relative shrink-0 px-4 pb-4 w-full")
                  .children(DemoComposer(h)),
              ),
          ),
      ),
    h.div
      .class(
        "relative mt-6 flex w-full flex-wrap items-center justify-end sm:justify-between gap-2 max-w-7xl px-4 sm:px-6 transition-[opacity,transform] duration-[400ms] ease-out opacity-100 translate-y-0",
      )
      .children(
        h.div.class("hidden sm:block"),
        h.div
          .class("flex flex-wrap items-center justify-center gap-2")
          .children(
            options.useCaseLabels.map((label, index) =>
              h.div
                .key(label)
                .class(
                  index === 0
                    ? "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-2 h-8 text-medium rounded-full shadow-lg shadow-default/50 bg-default text-default-foreground cursor-pointer select-none"
                    : "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-2 h-8 text-medium rounded-full bg-default/40 text-default-700 cursor-pointer select-none",
                )
                .children(
                  h.span
                    .class("flex-1 text-inherit font-normal px-2")
                    .children(label),
                ),
            ),
          ),
        h.button
          .attr("type", "button")
          .attr("aria-label", "Retry")
          .attr("title", "Replay demo")
          .class(
            "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 text-small gap-2 rounded-full px-0 !gap-0 transition-transform-colors-opacity motion-reduce:transition-none bg-default/40 text-default-700 min-w-10 w-10 h-10 data-[hover=true]:opacity-hover",
          )
          .children(HomeGlyph(h, "RedoIcon", 20)),
      ),
  );

// `input({ variant: "flat", color: "default", size: "lg", radius: "md" })`
// for a Textarea with minRows=1, merged with DummyComposer's classNames.
const COMPOSER_FIELD =
  "w-full bg-transparent !outline-solid placeholder:text-foreground-500 focus-visible:outline-solid outline-transparent data-[has-start-content=true]:ps-1.5 data-[has-end-content=true]:pe-1.5 data-[type=color]:rounded-none file:cursor-pointer file:bg-transparent file:border-0 autofill:bg-transparent bg-clip-text dark:autofill:[-webkit-text-fill-color:hsl(var(--heroui-foreground))] [&::-ms-reveal]:hidden text-medium resize-none data-[hide-scroll=true]:scrollbar-hide group-data-[has-value=true]:text-default-foreground pt-0 transition-height !duration-100 motion-reduce:transition-none font-light";
const COMPOSER_WRAPPER =
  "relative w-full inline-flex tap-highlight-transparent bg-default-100 group-data-[focus=true]:bg-default-100 min-h-12 rounded-medium flex-col items-start justify-center !h-auto transition-background motion-reduce:transition-none !duration-150 outline-solid outline-transparent group-data-[focus-visible=true]:z-10 group-data-[focus-visible=true]:ring-2 group-data-[focus-visible=true]:ring-offset-background group-data-[focus-visible=true]:ring-offset-0 h-16 py-2.5 gap-0 px-3 data-[hover=true]:bg-zinc-800 group-data-[focus-visible=true]:ring-zinc-800 shadow-none";
const COMPOSER_INNER =
  "inline-flex w-full h-full box-border group-data-[has-label=true]:items-start pb-0.5 items-center";
const COMPOSER_KBD =
  "px-1.5 py-0.5 inline-flex space-x-0.5 rtl:space-x-reverse items-center font-sans font-normal text-center text-small shadow-small text-foreground-600 rounded-small bg-zinc-700";

/**
 * `DummyComposer` at rest: HeroUI's Textarea with an empty value, its
 * placeholder and the `/` kbd hint, then the toolbar. The textarea is
 * autofocused in React, so the wrapper carries the focus-visible ring.
 */
const DemoComposer = <M>(h: H<M>): View.Content<M, never> =>
  h.div.class("mx-auto flex w-full max-w-7xl flex-col items-center").children(
    h.div.class("searchbar_container relative w-full pb-1").children(
      h.div
        .class("searchbar absolute bottom-full z-200 -mb-3 w-full max-w-lg")
        .children(h.div),
      h.div
        .class("relative z-2 rounded-3xl bg-zinc-800 px-1 pt-1 pb-2 searchbar")
        .children(
          h.form
            .attr("aria-label", "Demo chat input - not a real form submission")
            .attr("data-demo", "true")
            .children(
              h.div
                .attr("data-slot", "base")
                .attr("data-filled", "true")
                .attr("data-filled-within", "true")
                .attr("data-focus", "true")
                .attr("data-focus-within", "true")
                .attr("data-focus-visible", "true")
                .attr("data-has-helper", "false")
                .attr("data-has-label", "false")
                .class("group flex flex-col data-[hidden=true]:hidden w-full")
                .children(
                  h.div
                    .attr("data-slot", "input-wrapper")
                    .attr("data-focus", "true")
                    .attr("data-focus-visible", "true")
                    .class(COMPOSER_WRAPPER)
                    .style({ cursor: "text" })
                    .children(
                      h.div
                        .attr("data-slot", "inner-wrapper")
                        .class(COMPOSER_INNER)
                        .children(
                          h.textarea
                            .attr("data-slot", "input")
                            .attr("data-filled-within", "true")
                            .attr("data-has-end-content", "true")
                            .attr("data-type", "text")
                            .attr("autofocus", "true")
                            .attr("placeholder", "What can I do for you today?")
                            .attr("rows", "1")
                            .value("")
                            .class(COMPOSER_FIELD)
                            .style({ height: "24px", overflowY: "hidden" }),
                          h.div
                            .class(
                              "flex items-center gap-1 text-xs text-nowrap text-foreground-500",
                            )
                            .children(
                              h.kbd
                                .class(COMPOSER_KBD)
                                .children(h.span.children("/")),
                              "for tools",
                            ),
                        ),
                    ),
                ),
            ),
          h.div.class("flex items-center justify-between px-2 pt-1").children(
            h.div.class("flex items-center justify-start gap-2").children(
              h.button
                .attr("aria-label", "Add context or attach files")
                .class(
                  "inline-flex items-center active:scale-95 transition-all! duration-300 justify-center gap-2 whitespace-nowrap text-sm font-medium transition-all disabled:pointer-events-none disabled:opacity-50 [&_svg]:pointer-events-none [&_svg:not([class*='size-'])]:size-4 shrink-0 [&_svg]:shrink-0 outline-none focus-visible:border-ring focus-visible:ring-ring/50 focus-visible:ring-[3px] aria-invalid:ring-destructive/20 dark:aria-invalid:ring-destructive/40 aria-invalid:border-destructive size-9 group relative h-9 w-9 rounded-full border-none bg-zinc-700 p-0 hover:bg-zinc-600/90 cursor-pointer",
                )
                .children(
                  HomeGlyph(
                    h,
                    "PlusSignIcon",
                    24,
                    "min-h-[23px] min-w-[23px] text-zinc-400!",
                  ),
                  h.span
                    .attr("aria-hidden", "true")
                    .class(
                      "absolute -top-0 -right-0 h-2 w-2 rounded-full bg-primary opacity-0 transition",
                    ),
                ),
              h.button
                .attr("aria-label", "Browse all tools")
                .class(
                  "inline-flex items-center active:scale-95 transition-all! duration-300 justify-center gap-2 whitespace-nowrap text-sm font-medium transition-all disabled:pointer-events-none disabled:opacity-50 [&_svg]:pointer-events-none [&_svg:not([class*='size-'])]:size-4 shrink-0 [&_svg]:shrink-0 outline-none focus-visible:border-ring focus-visible:ring-ring/50 focus-visible:ring-[3px] aria-invalid:ring-destructive/20 dark:aria-invalid:ring-destructive/40 aria-invalid:border-destructive size-9 group w- relative h-9 rounded-full border-none bg-zinc-700 p-0 text-zinc-400 hover:bg-zinc-600/90 cursor-pointer",
                )
                .children(
                  HomeGlyph(h, "ToolsIcon", 30, "min-h-[23px] min-w-[23px]"),
                ),
            ),
            h.button
              .attr("type", "submit")
              .attr("aria-label", "Send message")
              .disabled(true)
              .class(
                "inline-flex items-center active:scale-95 transition-all! duration-300 justify-center gap-2 whitespace-nowrap font-medium transition-all disabled:pointer-events-none [&_svg]:pointer-events-none [&_svg:not([class*='size-'])]:size-4 shrink-0 [&_svg]:shrink-0 outline-none focus-visible:border-ring focus-visible:ring-ring/50 focus-visible:ring-[3px] aria-invalid:ring-destructive/20 dark:aria-invalid:ring-destructive/40 aria-invalid:border-destructive size-9 h-9 w-9 rounded-full bg-primary p-0 text-xl hover:bg-primary/90 disabled:opacity-50 cursor-pointer",
              )
              .children(HomeGlyph(h, "ArrowUp02Icon", 40, "min-h-5 min-w-5")),
          ),
        ),
    ),
  );
