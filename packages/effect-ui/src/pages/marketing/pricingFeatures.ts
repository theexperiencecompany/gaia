import type { PricingH } from "./pricing.types";

// ---------------------------------------------------------------------------
// PlanFeature
// ---------------------------------------------------------------------------

// apps/web/src/config/botPlatforms.ts.
const BOT_PLATFORM_LABELS = {
  telegram: "Telegram",
  whatsapp: "WhatsApp",
  imessage: "iMessage",
  slack: "Slack",
  discord: "Discord",
} as const;

type BotPlatform = keyof typeof BOT_PLATFORM_LABELS;

const BOT_PLATFORM_ICONS: Record<BotPlatform, string> = {
  telegram: "/images/icons/macos/telegram.webp",
  whatsapp: "/images/icons/macos/whatsapp.webp",
  imessage: "/images/icons/macos/imessage.webp",
  slack: "/images/icons/macos/slack.webp",
  discord: "/images/icons/macos/discord.webp",
};

const BOT_PLATFORMS: readonly BotPlatform[] = [
  "telegram",
  "whatsapp",
  "imessage",
  "slack",
  "discord",
];

const PLATFORM_BY_LABEL = new Map<string, BotPlatform>(
  BOT_PLATFORMS.map((platform) => [BOT_PLATFORM_LABELS[platform], platform]),
);

const PLATFORM_PATTERN = new RegExp(
  [...PLATFORM_BY_LABEL.keys()].join("|"),
  "g",
);

const SEPARATOR_ONLY = /^[\s,]*(?:&|and)?[\s,]*$/;

const FAN_ROTATIONS: Record<number, readonly string[]> = {
  1: ["rotate-0"],
  2: ["-rotate-6", "rotate-6"],
  3: ["-rotate-6", "rotate-0", "rotate-6"],
  4: ["-rotate-12", "-rotate-6", "rotate-6", "rotate-12"],
  5: ["-rotate-12", "-rotate-6", "rotate-0", "rotate-6", "rotate-12"],
};

const STACK_ORDER = ["z-[1]", "z-[2]", "z-[3]", "z-[4]", "z-[5]"];

interface PlatformRun {
  readonly platforms: BotPlatform[];
  readonly at: number;
}

function parseFeature(feature: string): {
  segments: string[];
  runs: PlatformRun[];
} {
  const segments: string[] = [];
  const runs: PlatformRun[] = [];
  let cursor = 0;

  for (const match of feature.matchAll(PLATFORM_PATTERN)) {
    const platform = PLATFORM_BY_LABEL.get(match[0]);
    if (platform === undefined || match.index === undefined) continue;

    const gap = feature.slice(cursor, match.index);
    const previous = runs.at(-1);
    if (previous !== undefined && SEPARATOR_ONLY.test(gap)) {
      previous.platforms.push(platform);
    } else {
      segments.push(gap);
      runs.push({ platforms: [platform], at: match.index });
    }
    cursor = match.index + match[0].length;
  }
  segments.push(feature.slice(cursor));

  return { segments, runs };
}

const PlatformIcons = (h: PricingH, platforms: readonly BotPlatform[]) => {
  const label = platforms
    .map((platform) => BOT_PLATFORM_LABELS[platform])
    .join(", ");

  if (platforms.length === 1) {
    const platform = platforms[0] as BotPlatform;
    return h.span
      .class("inline-flex items-center gap-1.5 whitespace-nowrap align-middle")
      .children(
        h.img
          .attr("src", BOT_PLATFORM_ICONS[platform])
          .attr("alt", "")
          .attr("width", "18")
          .attr("height", "18")
          .attr("aria-hidden", "true")
          .class("inline-block size-[18px] shrink-0 rounded-[5px]"),
        BOT_PLATFORM_LABELS[platform],
      );
  }

  return h.span
    .attr("role", "img")
    .attr("aria-label", label)
    .attr("title", label)
    .class(
      "-space-x-1 ml-1.5 inline-flex h-5 items-center align-middle leading-none",
    )
    .children(
      platforms.map((platform, index) =>
        h.span
          .key(platform)
          .class(
            `relative block size-5 ${FAN_ROTATIONS[platforms.length]?.[index] ?? "rotate-0"} ${STACK_ORDER[index] ?? "z-0"}`,
          )
          .children(
            h.img
              .attr("src", BOT_PLATFORM_ICONS[platform])
              .attr("alt", "")
              .attr("width", "256")
              .attr("height", "256")
              .attr("sizes", "48px")
              .attr("aria-hidden", "true")
              .class(
                "absolute inset-0 h-full w-full object-contain drop-shadow-[0_1px_2px_rgba(0,0,0,0.55)] transition hover:-translate-y-0.5 hover:scale-110",
              ),
          ),
      ),
    );
};

export const PlanFeature = (h: PricingH, feature: string) => {
  const { segments, runs } = parseFeature(feature);

  if (runs.length === 0) {
    return h.span.class("whitespace-nowrap text-zinc-300").children(feature);
  }

  return h.span.class("text-zinc-300").children(
    segments[0] ?? "",
    runs.map((run, index) =>
      h.span
        .key(String(run.at))
        .children(PlatformIcons(h, run.platforms), segments[index + 1] ?? ""),
    ),
  );
};
