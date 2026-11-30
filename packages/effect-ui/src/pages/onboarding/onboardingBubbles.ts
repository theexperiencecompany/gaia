import type { TranscriptMessage } from "./onboarding.types";
import { messageBreakToken, typographic } from "./onboardingCopy";
import type { OnboardingH } from "./onboardingModel";
import {
  MARKDOWN_WRAPPER,
  PROSE_BOT_CLASS,
  PROSE_USER_CLASS,
} from "./onboardingStyles";

const BotAvatar = (h: OnboardingH) =>
  h.div
    .class("absolute bottom-0 left-0 z-5 transition duration-900 max-md:hidden")
    .children(
      h.img
        .attr("alt", "GAIA Logo")
        .attr("src", "/images/logos/logo.webp")
        .attr("width", "30")
        .attr("height", "30"),
    );

const BotFooter = (h: OnboardingH) =>
  h.div
    .class("ml-10.75 flex flex-col")
    .children(
      h.div
        .attr("style", "opacity:1;visibility:visible")
        .class("flex flex-col transition-all hidden"),
    );

const bubbleParts = (text: string): readonly string[] =>
  text
    .split(messageBreakToken)
    .map((part) => part.trim())
    .filter((part) => part.length > 0);

const markdownPart = (h: OnboardingH, part: string, className: string) =>
  h.div
    .class(className)
    .children(
      h.div
        .class("")
        .children(
          h.div
            .class("flex flex-col gap-3")
            .children(
              h.div
                .class(PROSE_BOT_CLASS)
                .children(
                  h.div
                    .class(MARKDOWN_WRAPPER)
                    .children(h.p().children(typographic(part))),
                ),
            ),
        ),
    );

export const BotBubble = (h: OnboardingH, lines: readonly string[]) => {
  const text = lines.join(messageBreakToken);
  const parts = bubbleParts(text);
  return h.div
    .class(
      "max-sm:[&_.imessage-bubble]:max-w-full max-sm:[&_.imessage-bubble]:pr-3",
    )
    .children(
      h.div
        .attr("id", "")
        .class("relative flex flex-col")
        .children(
          h.div.class("relative").children(
            BotAvatar(h),
            h.div.class("chatbubblebot_parent pl-10.75 max-md:pl-0").children(
              h.div.class("flex w-full flex-col gap-2").children(
                h.div.class("chat_bubble_container").children(
                  h.div.class("flex flex-col").children(
                    parts.map((part, index) => {
                      const isSingle = parts.length === 1;
                      const isLast = index === parts.length - 1;
                      const grouped =
                        isSingle || isLast
                          ? "imessage-grouped-last"
                          : index === 0
                            ? "imessage-grouped-first mb-1.5"
                            : "imessage-grouped-middle mb-1.5";
                      return markdownPart(
                        h,
                        part,
                        `imessage-bubble imessage-from-them ${grouped}`,
                      ).key(`${index}`);
                    }),
                  ),
                ),
              ),
            ),
          ),
          BotFooter(h),
        ),
    );
};

const UserBubble = (h: OnboardingH, text: string) =>
  h.div
    .attr("style", "content-visibility:auto;contain-intrinsic-size:0 80px")
    .class("group flex w-full justify-end gap-3")
    .children(
      h.div.class("flex flex-col items-end gap-1").children(
        h.div
          .attr("id", "")
          .class("flex items-end gap-1")
          .children(
            h.div
              .class(
                "chat_bubble_container user transition-opacity duration-300 opacity-100",
              )
              .children(
                h.div
                  .class("relative imessage-bubble imessage-from-me")
                  .children(
                    h.div
                      .class("max-w-[30vw] select-text text-[15px]")
                      .children(
                        h.div
                          .class(PROSE_USER_CLASS)
                          .children(
                            h.div
                              .class(MARKDOWN_WRAPPER)
                              .children(h.p().children(typographic(text))),
                          ),
                      ),
                  ),
              ),
            h.div.class("min-w-10").children(
              h.span
                .attr("data-slot", "avatar")
                .class(
                  "relative flex size-8 shrink-0 overflow-hidden rounded-full rounded-full bg-black",
                )
                .children(
                  h.span
                    .attr("data-slot", "avatar-fallback")
                    .class(
                      "bg-muted flex size-full items-center justify-center rounded-full",
                    )
                    .children(
                      h.img
                        .attr("src", "/images/avatars/default.webp")
                        .attr("width", "35")
                        .attr("height", "35")
                        .attr("alt", "Default profile picture"),
                    ),
                ),
            ),
          ),
      ),
    );

export const MessageBlock = (h: OnboardingH, message: TranscriptMessage) =>
  h.div
    .key(message.id)
    .class("mb-4")
    .children(
      message.type === "bot"
        ? BotBubble(h, message.content)
        : h.div
            .class("flex items-end justify-end gap-0")
            .children(UserBubble(h, message.content.join(messageBreakToken))),
    );
