import { AnimateIntroScene } from "./onboardingCommands";
import type { OnboardingH, OnboardingModel } from "./onboardingModel";

export const IntroOverlay = (h: OnboardingH, model: OnboardingModel) => {
  const exiting = model.introScene === "3" && model.introExiting;
  const sceneOneWords = ["Welcome", "to", "GAIA"] as const;
  const charOffsets: number[] = [];
  for (let index = 0; index < sceneOneWords.length; index++) {
    const previous = charOffsets[index - 1];
    charOffsets.push(
      index === 0
        ? 0
        : (previous ?? 0) + (sceneOneWords[index - 1]?.length ?? 0) + 1,
    );
  }

  const sceneTwoWords = "Your personal AI assistant".split(" ");

  return h.div
    .attr("aria-hidden", "true")
    .attr(
      "style",
      `opacity:${exiting ? "0" : "1"};filter:${exiting ? "blur(8px)" : "blur(0px)"};transition:opacity 900ms cubic-bezier(0.19,1,0.22,1),filter 900ms cubic-bezier(0.19,1,0.22,1)`,
    )
    .class(
      "pointer-events-none fixed inset-0 z-[60] flex items-center justify-center overflow-hidden bg-black",
    )
    .children(
      h.div
        .attr(
          "style",
          "background-image:url('/images/wallpapers/bands_gradient_black.png')",
        )
        .class("absolute inset-0 bg-center bg-cover"),
      h.div
        .attr(
          "style",
          "font-family:var(--font-aeonik), system-ui, sans-serif;font-weight:700;letter-spacing:-0.04em;line-height:1.05",
        )
        .class("relative z-10 px-8 text-center text-white")
        .children(
          model.introScene === "1"
            ? h.h1
                .attr("style", "font-size:clamp(48px, 9vw, 120px)")
                .class(
                  "m-0 flex flex-wrap items-center justify-center gap-x-[0.25em]",
                )
                .onMount(AnimateIntroScene({ kind: "char" }))
                .children(
                  sceneOneWords.map((word, wordIndex) =>
                    h.span.class("inline-flex whitespace-nowrap").children(
                      word.split("").map((char, charIndex) => {
                        const position =
                          (charOffsets[wordIndex] ?? 0) + charIndex;
                        return h.span
                          .key(`${wordIndex}-${charIndex}`)
                          .attr("data-intro-item", "char")
                          .attr("data-intro-index", String(position))
                          .class("inline-block")
                          .children(char);
                      }),
                    ),
                  ),
                )
            : null,
          model.introScene === "2"
            ? h.h1
                .attr(
                  "style",
                  "font-size:clamp(22px, 3.2vw, 44px);letter-spacing:-0.02em;font-weight:500",
                )
                .class(
                  "m-0 flex flex-wrap items-center justify-center gap-x-[0.28em]",
                )
                .onMount(AnimateIntroScene({ kind: "word" }))
                .children(
                  sceneTwoWords.map((word, index) =>
                    h.span
                      .key(`${index}`)
                      .attr("data-intro-item", "word")
                      .class("inline-block")
                      .children(word),
                  ),
                )
            : null,
        ),
    );
};
