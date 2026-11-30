import type { View } from "@effect/ui";
import type { H } from "@effect/ui/html/Html";
import { SF_STACK } from "./homeIMessage";
import type { ChatMessage } from "./homeMessages";
import { bubbleMeta, CurvedBubble, ThreadGroup } from "./homeMessages";
import { MicIcon } from "./homeWhatsApp";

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
