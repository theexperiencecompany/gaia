import type { View } from "@effect/ui";
import type { H } from "@effect/ui/html/Html";
import { HomeGlyph } from "./homeChatDemos";
import { BLUE_STYLE } from "./homeCta";
import { LargeHeader } from "./homeSplits";

// ---------------------------------------------------------------------------
// Tired of boring assistants (the tool constellation)
// ---------------------------------------------------------------------------

interface ToolIcon {
  readonly src: string;
  readonly alt: string;
  readonly size: number;
  readonly top: string;
  readonly left: string;
  readonly rotate: number;
  readonly opacity: number;
  readonly blur: number;
  readonly hideMobile?: boolean;
}

const TOOL_ICONS: readonly ToolIcon[] = [
  {
    src: "/images/icons/macos/mail.png",
    alt: "Mail",
    size: 66,
    top: "27%",
    left: "76%",
    rotate: -6,
    opacity: 0.92,
    blur: 0,
  },
  {
    src: "/images/icons/macos/calendar.webp",
    alt: "Calendar",
    size: 64,
    top: "33%",
    left: "21%",
    rotate: 8,
    opacity: 0.92,
    blur: 0,
  },
  {
    src: "/images/icons/macos/slack.webp",
    alt: "Slack",
    size: 60,
    top: "69%",
    left: "73%",
    rotate: -10,
    opacity: 0.88,
    blur: 0,
  },
  {
    src: "/images/icons/macos/notion.webp",
    alt: "Notion",
    size: 62,
    top: "71%",
    left: "23%",
    rotate: 12,
    opacity: 0.88,
    blur: 0,
  },
  {
    src: "/images/icons/macos/drive.webp",
    alt: "Google Drive",
    size: 58,
    top: "24%",
    left: "41%",
    rotate: 5,
    opacity: 0.88,
    blur: 0,
  },
  {
    src: "/images/icons/macos/github.webp",
    alt: "GitHub",
    size: 60,
    top: "70%",
    left: "41%",
    rotate: -8,
    opacity: 0.88,
    blur: 0,
  },
  {
    src: "/images/icons/macos/macos_weather.png",
    alt: "Weather",
    size: 62,
    top: "31%",
    left: "62%",
    rotate: 4,
    opacity: 0.9,
    blur: 0,
  },
  {
    src: "/images/icons/macos/figma.webp",
    alt: "Figma",
    size: 42,
    top: "10%",
    left: "53%",
    rotate: 15,
    opacity: 0.72,
    blur: 0.4,
  },
  {
    src: "/images/icons/macos/zoom.webp",
    alt: "Zoom",
    size: 40,
    top: "88%",
    left: "57%",
    rotate: -12,
    opacity: 0.72,
    blur: 0.5,
  },
  {
    src: "/images/icons/macos/linear.webp",
    alt: "Linear",
    size: 42,
    top: "41%",
    left: "89%",
    rotate: 8,
    opacity: 0.72,
    blur: 0.5,
  },
  {
    src: "/images/icons/macos/trello.webp",
    alt: "Trello",
    size: 40,
    top: "53%",
    left: "5%",
    rotate: -15,
    opacity: 0.72,
    blur: 0.5,
  },
  {
    src: "/images/icons/googledocs.webp",
    alt: "Google Docs",
    size: 42,
    top: "14%",
    left: "83%",
    rotate: -5,
    opacity: 0.75,
    blur: 0.4,
  },
  {
    src: "/images/icons/macos/todoist.webp",
    alt: "Todoist",
    size: 38,
    top: "83%",
    left: "14%",
    rotate: 10,
    opacity: 0.72,
    blur: 0.5,
  },
  {
    src: "/images/icons/macos/whatsapp.webp",
    alt: "WhatsApp",
    size: 42,
    top: "79%",
    left: "82%",
    rotate: -8,
    opacity: 0.72,
    blur: 0.4,
  },
  {
    src: "/images/icons/macos/notion_calendar.webp",
    alt: "Notion Calendar",
    size: 40,
    top: "17%",
    left: "12%",
    rotate: 12,
    opacity: 0.72,
    blur: 0.4,
  },
  {
    src: "/images/icons/macos/discord.webp",
    alt: "Discord",
    size: 40,
    top: "55%",
    left: "81%",
    rotate: 6,
    opacity: 0.7,
    blur: 0.3,
  },
  {
    src: "/images/icons/macos/asana.webp",
    alt: "Asana",
    size: 34,
    top: "2%",
    left: "19%",
    rotate: -18,
    opacity: 0.52,
    blur: 0.8,
    hideMobile: true,
  },
  {
    src: "/images/icons/macos/clickup.webp",
    alt: "ClickUp",
    size: 32,
    top: "3%",
    left: "77%",
    rotate: 12,
    opacity: 0.52,
    blur: 0.9,
    hideMobile: true,
  },
  {
    src: "/images/icons/linkedin.svg",
    alt: "LinkedIn",
    size: 34,
    top: "95%",
    left: "31%",
    rotate: -10,
    opacity: 0.52,
    blur: 0.8,
    hideMobile: true,
  },
  {
    src: "/images/icons/macos/instagram.webp",
    alt: "Instagram",
    size: 32,
    top: "93%",
    left: "75%",
    rotate: 15,
    opacity: 0.48,
    blur: 0.9,
    hideMobile: true,
  },
  {
    src: "/images/icons/googlesheets.webp",
    alt: "Google Sheets",
    size: 36,
    top: "55%",
    left: "96%",
    rotate: -6,
    opacity: 0.55,
    blur: 0.8,
    hideMobile: true,
  },
  {
    src: "/images/icons/macos/airtable.webp",
    alt: "Airtable",
    size: 32,
    top: "71%",
    left: "0%",
    rotate: 8,
    opacity: 0.52,
    blur: 0.9,
    hideMobile: true,
  },
  {
    src: "/images/icons/macos/youtube.webp",
    alt: "YouTube",
    size: 34,
    top: "7%",
    left: "93%",
    rotate: -12,
    opacity: 0.52,
    blur: 0.8,
    hideMobile: true,
  },
  {
    src: "/images/icons/macos/teams.webp",
    alt: "Microsoft Teams",
    size: 36,
    top: "92%",
    left: "4%",
    rotate: 10,
    opacity: 0.52,
    blur: 0.8,
    hideMobile: true,
  },
  {
    src: "/images/icons/macos/hubspot.webp",
    alt: "HubSpot",
    size: 28,
    top: "2%",
    left: "49%",
    rotate: -8,
    opacity: 0.38,
    blur: 1.5,
    hideMobile: true,
  },
];

const mobileScale = (size: number): number => Math.round(size * 0.7);

const Constellation = <M>(h: H<M>): View.Content<M, never> =>
  h.div
    .class(
      "relative mt-8 aspect-square w-full max-w-2xl sm:mt-12 overflow-hidden sm:overflow-visible",
    )
    .style({
      background:
        "radial-gradient(circle at center, rgba(0, 187, 255, 0.05) 0%, transparent 60%)",
    })
    .children(
      h
        .el("style")
        .children(
          TOOL_ICONS.map(
            (icon) =>
              `[data-tool="${icon.alt}"]{width:${icon.size}px;height:${icon.size}px}@media (max-width: 639px){[data-tool="${icon.alt}"]{width:${mobileScale(icon.size)}px;height:${mobileScale(icon.size)}px}}`,
          ).join(""),
        ),
      h.div
        .class(
          "absolute left-1/2 top-1/2 z-10 -translate-x-1/2 -translate-y-1/2",
        )
        .children(
          h.img
            .attr("src", "/images/logos/macos.png")
            .attr("alt", "GAIA Logo")
            .attr("width", "120")
            .attr("height", "120")
            .attr("loading", "lazy")
            .class("rounded-[31px]")
            .style({ boxShadow: "0px 0px 120px 50px rgba(0, 187, 255, 0.2)" }),
        ),
      TOOL_ICONS.map((icon) =>
        h.div
          .key(icon.alt)
          .class(
            icon.hideMobile === true ? "absolute hidden sm:block" : "absolute",
          )
          .style({
            top: icon.top,
            left: icon.left,
            opacity: String(icon.opacity),
            filter: icon.blur > 0 ? `blur(${icon.blur}px)` : undefined,
          })
          .children(
            h.div.class("tool-icon-btn").children(
              h.img
                .attr("src", icon.src)
                .attr("alt", `${icon.alt} logo`)
                .attr("width", String(icon.size))
                .attr("height", String(icon.size))
                .attr("data-tool", icon.alt)
                .attr("loading", "lazy")
                .class("rounded-xl object-contain")
                .style({
                  transform: `rotate(${icon.rotate}deg)`,
                }),
            ),
          ),
      ),
    );

export const TiredBoringAssistants = <M>(h: H<M>): View.Content<M, never> =>
  h.section
    .class(
      "relative flex flex-col items-center justify-center px-4 sm:px-6 py-12 sm:py-20",
    )
    .children(
      LargeHeader(h, {
        chipText: "Stop context-switching",
        heading: "Every tool. One assistant.",
        subHeading:
          "Plug in your stack once. GAIA takes action across Gmail, Slack, Notion, Calendar and 100+ more.",
      }),
      Constellation(h),
      h.a
        .attr("href", "/integrations")
        .class("mt-6 sm:mt-8")
        .children(
          h.button
            .class(
              "inline-flex items-center justify-center overflow-hidden dark:bg-zinc-500 dark:text-white whitespace-nowrap text-sm font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50 relative bg-primary text-primary-foreground border border-primary/50 shadow-md before:absolute before:inset-0 before:border-t before:bg-gradient-to-b before:to-transparent cursor-pointer transition-transform duration-200 active:scale-[0.96] subpixel-antialiased gap-2 h-10 px-4 py-2 rounded-xl before:rounded-xl hover:bg-[color:var(--hover-bg)] before:border-[color:var(--border)] before:from-[color:var(--gradient)] hover:opacity-80",
            )
            .style(BLUE_STYLE)
            .children(
              "See All Integrations",
              HomeGlyph(h, "CircleArrowRight02Icon", 20),
            ),
        ),
    );
