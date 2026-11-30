import type { View } from "@effect/ui";
import type { H } from "@effect/ui/html/Html";
import type { ChatMessage } from "./homeMessages";
import { CurvedBubble } from "./homeMessages";

// ---------------------------------------------------------------------------
// iMessage (the Workflows section)
// ---------------------------------------------------------------------------

export const SF_STACK =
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
