import type { View } from "@effect/ui";
import type { H } from "@effect/ui/html/Html";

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

export const CurvedBubble = <M>(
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

export const bubbleMeta = <M>(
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

export const ThreadGroup = <M>(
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
