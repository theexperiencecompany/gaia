import type { View } from "@effect/ui";
import type { H } from "@effect/ui/html/Html";
import type { ChatMessage } from "./homeChatDemos";
import { HomeGlyph, WhatsAppDemo, WhatsAppPhone } from "./homeChatDemos";
import { BLUE_STYLE } from "./homeCta";
import { LargeHeader } from "./homeSplits";

// ---------------------------------------------------------------------------
// Bots showcase
// ---------------------------------------------------------------------------

const BOTS_PLATFORMS = [
  {
    id: "whatsapp",
    name: "WhatsApp",
    icon: "/images/icons/macos/whatsapp.webp",
  },
  {
    id: "telegram",
    name: "Telegram",
    icon: "/images/icons/macos/telegram.webp",
  },
  { id: "slack", name: "Slack", icon: "/images/icons/macos/slack.webp" },
  { id: "discord", name: "Discord", icon: "/images/icons/macos/discord.webp" },
  {
    id: "imessage",
    name: "iMessage",
    icon: "/images/icons/macos/imessage.webp",
  },
] as const;

const BOTS_MESSAGES: readonly ChatMessage[] = [
  {
    from: "them",
    text: "morning ☀️ you've got 4 back to back from 9.30, plus that investor draft you flagged yesterday",
    time: "9:02",
  },
];

const PlatformChip = <M>(
  h: H<M>,
  platform: (typeof BOTS_PLATFORMS)[number],
  active: boolean,
): View.Content<M, never> =>
  h.div
    .key(platform.id)
    .attr("role", "tab")
    .attr("aria-selected", active ? "true" : "false")
    .class(
      active
        ? "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-2 h-8 text-medium rounded-full bg-primary text-primary-foreground cursor-pointer select-none"
        : "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-2 h-8 text-medium rounded-full bg-default/40 text-default-700 cursor-pointer select-none",
    )
    .children(
      h.img
        .attr("src", platform.icon)
        .attr("alt", "")
        .attr("width", "20")
        .attr("height", "20")
        .attr("aria-hidden", "true")
        .class("max-h-[80%] h-5 w-5 shrink-0 rounded"),
      h.span
        .class("flex-1 text-inherit font-normal px-2")
        .children(platform.name),
    );

const PrimaryPlatformCta = <M>(h: H<M>): View.Content<M, never> =>
  h.button
    .attr("type", "button")
    .class(
      "inline-flex items-center justify-center overflow-hidden dark:bg-zinc-500 dark:text-white whitespace-nowrap text-sm font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50 relative bg-primary text-primary-foreground border border-primary/50 shadow-md before:absolute before:inset-0 before:border-t before:bg-gradient-to-b before:to-transparent cursor-pointer transition-transform duration-200 active:scale-[0.96] subpixel-antialiased gap-2 px-4 py-2 h-10 rounded-full pr-4 pl-1.5 before:rounded-full hover:bg-[color:var(--hover-bg)] before:border-[color:var(--border)] before:from-[color:var(--gradient)] hover:opacity-80",
    )
    .style(BLUE_STYLE)
    .children(
      h.span
        .class("flex items-center gap-2")
        .children(
          h.img
            .attr("src", "/images/icons/macos/whatsapp.webp")
            .attr("alt", "")
            .attr("width", "28")
            .attr("height", "28")
            .attr("aria-hidden", "true")
            .class("h-7 w-7 shrink-0 rounded"),
          "Message on WhatsApp",
          HomeGlyph(h, "CircleArrowRight02Icon", 18),
        ),
    );

const CTAGroup = <M>(h: H<M>): View.Content<M, never> =>
  h.div
    .class(
      "relative flex w-[390px] max-w-full items-center justify-center sm:w-[429px]",
    )
    .children(
      h.div
        .class(
          "-left-24 -translate-y-1/2 absolute top-1/2 flex items-center gap-2",
        )
        .children(
          h.button
            .attr("type", "button")
            .attr("aria-label", "Previous platform")
            .class(
              "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 text-small gap-2 rounded-full px-0 !gap-0 transition-transform-colors-opacity motion-reduce:transition-none bg-default/40 text-default-700 min-w-10 w-10 h-10 data-[hover=true]:opacity-hover p-0 text-zinc-500 transition-colors hover:text-zinc-200",
            )
            .children(HomeGlyph(h, "ArrowLeft02Icon", 24)),
          h.button
            .attr("type", "button")
            .attr("aria-label", "Next platform")
            .class(
              "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 text-small gap-2 rounded-full px-0 !gap-0 transition-transform-colors-opacity motion-reduce:transition-none bg-default/40 text-default-700 min-w-10 w-10 h-10 data-[hover=true]:opacity-hover p-0 text-zinc-500 transition-colors hover:text-zinc-200",
            )
            .children(HomeGlyph(h, "ArrowRight02Icon", 24)),
        ),
      PrimaryPlatformCta(h),
    );

export const BotsShowcase = <M>(h: H<M>): View.Content<M, never> =>
  h.section
    .class(
      "relative flex w-full flex-col items-center px-4 py-20 sm:px-6 sm:py-24 lg:px-8",
    )
    .children(
      h.div.class("flex w-full max-w-6xl flex-col items-center gap-8").children(
        LargeHeader(h, {
          chipText: "Available everywhere",
          heading: "Reach GAIA from anywhere",
          subHeading:
            "No new app to learn. Just open the one you already have open.",
        }),
        h.div.class("w-full").children(
          h.div.class("flex w-full flex-col items-center gap-8").children(
            h.div
              .attr("role", "tablist")
              .attr("aria-label", "Choose a platform")
              .class("flex flex-wrap items-center justify-center gap-2")
              .children(
                BOTS_PLATFORMS.map((platform, index) =>
                  PlatformChip(h, platform, index === 0),
                ),
              ),
            h.div.children(
              h.div.class("relative isolate sm:pb-[82px]").children(
                h.div
                  .attr("aria-hidden", "true")
                  .class(
                    "-z-10 pointer-events-none absolute -inset-x-[28rem] -inset-y-[20rem]",
                  )
                  .style({
                    backgroundImage:
                      "radial-gradient(closest-side, rgba(0,187,255,0.7), rgba(0,187,255,0.25) 35%, rgba(0,187,255,0.06) 65%, transparent 80%)",
                    filter: "blur(18px)",
                  }),
                WhatsAppPhone(
                  h,
                  WhatsAppDemo(h, {
                    title: "GAIA",
                    messages: BOTS_MESSAGES,
                  }),
                ),
              ),
            ),
            h.div
              .class("relative flex w-full justify-center pt-2")
              .children(
                h.div
                  .attr("aria-hidden", "false")
                  .class("opacity-100")
                  .children(CTAGroup(h)),
              ),
          ),
        ),
      ),
    );
