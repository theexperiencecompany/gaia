import { BotBubble } from "./onboardingBubbles";
import {
  HOSTED_PLATFORMS,
  PLATFORM_ICONS,
  PLATFORM_INTRO_LINES,
  PLATFORM_LABELS,
  PLATFORM_LINKS,
} from "./onboardingCopy";
import {
  type OnboardingH,
  OnboardingMessage,
  type OnboardingModel,
} from "./onboardingModel";
import { BUTTON_FLAT_MD, PLATFORM_BUTTON_CLASS } from "./onboardingStyles";

export const PlatformStage = (h: OnboardingH, _model: OnboardingModel) =>
  h.div().children(
    h.div.class("mt-4 flex flex-col gap-3").children(
      BotBubble(h, PLATFORM_INTRO_LINES),
      h.div.children(
        h.div.class("flex flex-col items-start gap-2 sm:ml-10.75").children(
          h.div.class("flex flex-wrap gap-2").children(
            HOSTED_PLATFORMS.map((platform) =>
              h.div.key(platform).children(
                h.button
                  .attr(
                    "style",
                    "background:linear-gradient(to bottom, #444, #000);border-color:#111113;color:#ffffff;box-shadow:none",
                  )
                  .class(PLATFORM_BUTTON_CLASS)
                  .on("click", () => {
                    // iMessage registers a number in React's modal, which this
                    // port does not draw; skipping is the honest advance.
                    if (platform === "imessage") {
                      return OnboardingMessage.SkippedPlatforms();
                    }
                    if (typeof window !== "undefined") {
                      window.open(
                        PLATFORM_LINKS[platform],
                        "_blank",
                        "noopener,noreferrer",
                      );
                    }
                    return OnboardingMessage.ConnectedPlatform({ platform });
                  })
                  .children(
                    h.img
                      .attr("src", PLATFORM_ICONS[platform])
                      .attr("alt", PLATFORM_LABELS[platform])
                      .attr("width", "100")
                      .attr("height", "100")
                      .class("size-6 max-h-6 max-w-6"),
                    PLATFORM_LABELS[platform],
                  ),
              ),
            ),
          ),
          h.div.class("flex flex-col items-start gap-1").children(
            h.button
              .class(BUTTON_FLAT_MD)
              .on("click", () => OnboardingMessage.SkippedPlatforms())
              .children("Skip"),
            h.p
              .class(
                "flex flex-wrap items-center gap-1 px-1 text-xs text-zinc-400",
              )
              .children(
                "Don't worry, you can connect more platforms like ",
                h.span
                  .class("inline-flex items-center gap-1 text-zinc-300")
                  .children(
                    h.img
                      .attr("src", "/images/icons/macos/slack.webp")
                      .attr("alt", "")
                      .attr("width", "100")
                      .attr("height", "100")
                      .class("size-3.5"),
                    "Slack",
                  ),
                " and ",
                h.span
                  .class("inline-flex items-center gap-1 text-zinc-300")
                  .children(
                    h.img
                      .attr("src", "/images/icons/macos/discord.webp")
                      .attr("alt", "")
                      .attr("width", "100")
                      .attr("height", "100")
                      .class("size-3.5"),
                    "Discord",
                  ),
                " later.",
              ),
          ),
        ),
      ),
    ),
  );
