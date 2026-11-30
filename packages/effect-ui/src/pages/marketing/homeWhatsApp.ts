import type { View } from "@effect/ui";
import type { H } from "@effect/ui/html/Html";
import { SF_STACK } from "./homeIMessage";
import type { ChatMessage } from "./homeMessages";
import { bubbleMeta, CurvedBubble, ThreadGroup } from "./homeMessages";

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

export const MicIcon = <M>(h: H<M>, size: number): View.Content<M, never> =>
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
