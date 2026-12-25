"use client";

import { Chip, Modal, useOverlayState } from "@heroui/react";
import { Fire02Icon, Share08Icon } from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import {
  ACTIVITY_TIER_LABELS,
  activityShareText,
  type HeatmapCell,
  heatmapLevel,
  heatmapWeeks,
  monthAbove,
} from "@shared/settings";
import type { UsageActivity } from "@shared/types";
import { formatCompactNumber } from "@shared/utils";
import confetti from "canvas-confetti";
import Image from "next/image";
import {
  type MouseEvent,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { chipVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { shapeVariants } from "@/components/shared/shape";
import { MEDAL_CONFETTI } from "@/lib/confettiColors";
import { cn } from "@/lib/utils";
import { shareActivityCard } from "./shareActivityCard";
import { openTweetIntent } from "./shareTweet";

const EMPTY = "var(--color-card)";

/** Five-step activity ramp (empty → full accent). Cell coloring and the
 *  Less/More legend both read this so they can never disagree. */
const INTENSITY_RAMP = [
  EMPTY,
  "color-mix(in srgb, var(--color-accent) 30%, transparent)",
  "color-mix(in srgb, var(--color-accent) 52%, transparent)",
  "color-mix(in srgb, var(--color-accent) 78%, transparent)",
  "var(--color-accent)",
] as const;

// Rendered medal art (transparent PNGs). Gold + diamond ship as assets; silver, bronze
// and locked are the gold medal recolored at render time via CSS filters.
const TIERS = {
  diamond: {
    label: ACTIVITY_TIER_LABELS.diamond,
    src: "/badges/diamond.png",
    filter: "",
    confetti: MEDAL_CONFETTI.diamond,
  },
  gold: {
    label: ACTIVITY_TIER_LABELS.gold,
    src: "/badges/gold.png",
    filter: "",
    confetti: MEDAL_CONFETTI.gold,
  },
  silver: {
    label: ACTIVITY_TIER_LABELS.silver,
    src: "/badges/gold.png",
    filter: "grayscale(1) brightness(1.12) contrast(0.97)",
    confetti: MEDAL_CONFETTI.silver,
  },
  bronze: {
    label: ACTIVITY_TIER_LABELS.bronze,
    src: "/badges/gold.png",
    filter:
      "sepia(1) saturate(2.2) hue-rotate(-26deg) brightness(0.8) contrast(1.05)",
    confetti: MEDAL_CONFETTI.bronze,
  },
  locked: {
    label: ACTIVITY_TIER_LABELS.bronze,
    src: "/badges/gold.png",
    filter: "grayscale(1) brightness(0.5) blur(1.5px)",
    confetti: MEDAL_CONFETTI.locked,
  },
} as const;

function intensity(count: number | null, max: number): string {
  if (count === null) return "transparent";
  return INTENSITY_RAMP[heatmapLevel(count, max)];
}

/** Ranked users share a rendered image card; unranked fall back to plain text. */
async function shareActivity(activity: UsageActivity) {
  if (!activity.tier) {
    openTweetIntent(activityShareText(activity));
    return;
  }
  await shareActivityCard(activity, TIERS[activity.tier], intensity);
}

function Medal({
  tier,
  className,
}: Readonly<{
  tier: keyof typeof TIERS;
  className?: string;
}>) {
  const t = TIERS[tier];
  return (
    <Image
      src={t.src}
      alt=""
      aria-hidden
      draggable={false}
      width={96}
      height={96}
      // Small static local asset re-tinted via CSS filter — optimization would
      // only re-encode the tint's source pixels.
      unoptimized
      className={cn("object-contain", className)}
      style={t.filter ? { filter: t.filter } : undefined}
    />
  );
}

function fireBadgeConfetti(tier: keyof typeof TIERS) {
  const base: confetti.Options = {
    spread: 78,
    startVelocity: 42,
    ticks: 160,
    zIndex: 9999,
    colors: [...TIERS[tier].confetti],
  };
  confetti({ ...base, particleCount: 70, origin: { x: 0.5, y: 0.4 } });
  window.setTimeout(
    () =>
      confetti({
        ...base,
        particleCount: 45,
        angle: 60,
        origin: { x: 0.15, y: 0.5 },
      }),
    130,
  );
  window.setTimeout(
    () =>
      confetti({
        ...base,
        particleCount: 45,
        angle: 120,
        origin: { x: 0.85, y: 0.5 },
      }),
    130,
  );
}

/** The award / percentile bento — square, sits beside the day-by-day chart.
 *  Earned badges open a celebratory modal (large medal, share, confetti). */
export function ActivityBadge({
  tier,
  activity,
}: Readonly<{
  tier: UsageActivity["tier"];
  activity: UsageActivity;
}>) {
  const { isOpen, open: onOpen, setOpen: onOpenChange } = useOverlayState();

  useEffect(() => {
    if (isOpen && tier) fireBadgeConfetti(tier);
  }, [isOpen, tier]);

  if (!tier) {
    return (
      <div
        className={surfaceVariants({
          tone: "panel",
          className:
            "flex w-full shrink-0 flex-col @xl:w-44 items-center justify-start gap-1 text-center",
        })}
      >
        <Medal tier="locked" className="size-28 opacity-80" />
        <p className="mt-1 text-sm font-semibold text-ink-muted">Top 25%</p>
        <p className="text-2xs leading-tight text-ink-ghost">
          Keep using GAIA to earn your first badge
        </p>
      </div>
    );
  }

  const t = TIERS[tier];
  return (
    <>
      <GaiaButton
        variant="panel"
        shape="xl"
        onPress={onOpen}
        className="flex h-auto min-h-52 w-full shrink-0 @xl:w-44 flex-col items-center justify-center gap-1 text-center transition-colors"
      >
        <Medal tier={tier} className="size-28" />
        <p className="mt-1 text-lg font-semibold text-ink-strong">{t.label}</p>
        <p className="text-2xs leading-tight text-ink-faint">
          of GAIA users by activity
        </p>
      </GaiaButton>

      <Modal isOpen={isOpen} onOpenChange={onOpenChange}>
        <Modal.Backdrop variant="blur">
          <Modal.Container placement="center" size="sm">
            <Modal.Dialog>
              <Modal.CloseTrigger aria-label="Close" />
              <Modal.Body>
                {/* the body's own 24px/8px inset plus this makes the hero's 32px/40px */}
                <div className="flex flex-col items-center px-2 py-8 text-center">
                  <Medal tier={tier} className="size-44 drop-shadow-2xl" />
                  <p className="mt-6 text-2xl font-semibold text-ink-strong">
                    {t.label}
                  </p>
                  <p className="mt-1 text-sm text-ink-muted">
                    of GAIA users by activity
                  </p>
                  <div className="mt-5 flex items-center gap-5 text-sm text-ink-faint">
                    <span>
                      <span className="font-semibold text-ink">
                        {formatCompactNumber(activity.total)}
                      </span>{" "}
                      actions
                    </span>
                    <span>
                      <span className="font-semibold text-ink">
                        {activity.streak}
                      </span>
                      {"-day streak"}
                    </span>
                  </div>
                  <GaiaButton
                    shape="pill"
                    className="mt-7 font-medium"
                    onPress={() => void shareActivity(activity)}
                    variant="primary"
                  >
                    <Share08Icon size={16} />
                    Share
                  </GaiaButton>
                </div>
              </Modal.Body>
            </Modal.Dialog>
          </Modal.Container>
        </Modal.Backdrop>
      </Modal>
    </>
  );
}

export function UsageHeatmap({
  activity,
}: Readonly<{ activity: UsageActivity }>) {
  const gridRef = useRef<HTMLDivElement>(null);
  const [tip, setTip] = useState<{
    label: string;
    x: number;
    y: number;
  } | null>(null);

  const { weeks, max } = useMemo(() => heatmapWeeks(activity), [activity]);

  // One shared hover label positioned over the hovered cell — a grid of ~365
  // per-cell Tooltips is needlessly heavy for a single floating label.
  const showTip = useCallback(
    (e: MouseEvent<HTMLDivElement>, cell: HeatmapCell) => {
      const grid = gridRef.current;
      if (!grid || !cell.label) return;
      const cr = e.currentTarget.getBoundingClientRect();
      const gr = grid.getBoundingClientRect();
      setTip({
        label: cell.label,
        x: cr.left - gr.left + cr.width / 2,
        y: cr.top - gr.top - 4,
      });
    },
    [],
  );

  const hideTip = useCallback(() => setTip(null), []);

  if (!weeks.length) return null;

  return (
    <section className={surfaceVariants({ tone: "panel" })}>
      <div className="mb-4 flex items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <p className="text-base font-semibold text-ink-strong">
            GAIA&apos;s activity
          </p>
          <p className="text-sm text-ink-faint">
            <span className="font-medium tabular-nums text-ink-body">
              {formatCompactNumber(activity.total)}
            </span>{" "}
            actions
          </p>
          {activity.streak > 0 && (
            <Chip
              size="sm"
              variant="soft"
              className={shapeVariants({
                shape: "pill",
                className: chipVariants({ hue: "streak", className: "h-6" }),
              })}
            >
              <Fire02Icon size={13} />
              <Chip.Label className="flex items-center gap-1 text-xs font-medium">
                {activity.streak}-day streak
              </Chip.Label>
            </Chip>
          )}
        </div>
        <GaiaButton
          isIconOnly
          size="sm"
          variant="ghost"
          tone="muted"
          hoverTone="ink"
          className="shrink-0"
          aria-label="Share on X"
          onPress={() => void shareActivity(activity)}
        >
          <Share08Icon size={16} />
        </GaiaButton>
      </div>

      <div className="flex gap-0.75">
        {weeks.map((week, index) => (
          <div
            key={week[0].date}
            className="min-w-0 flex-1 text-3xs leading-none text-ink-faint"
          >
            <span className="whitespace-nowrap">
              {monthAbove(weeks, index)}
            </span>
          </div>
        ))}
      </div>
      <div ref={gridRef} className="relative mt-1 flex gap-0.75">
        {weeks.map((week) => (
          <div key={week[0].date} className="flex flex-1 flex-col gap-0.75">
            {week.map((cell) =>
              cell.count === null ? (
                // Padding day outside the range — no data, no hover label.
                <div key={cell.date} className="aspect-square rounded-xs" />
              ) : (
                <div
                  key={cell.date}
                  role="img"
                  aria-label={cell.label}
                  className="aspect-square rounded-xs bg-picked"
                  style={{ "--picked": intensity(cell.count, max) }}
                  onMouseEnter={(e) => showTip(e, cell)}
                  onMouseLeave={hideTip}
                />
              ),
            )}
          </div>
        ))}
        {tip && (
          <div
            className="pointer-events-none absolute z-10 -translate-x-1/2 -translate-y-full whitespace-nowrap rounded-md bg-control px-2 py-1 text-xs font-medium text-ink"
            style={{ left: tip.x, top: tip.y }}
          >
            {tip.label}
          </div>
        )}
      </div>
      <div className="mt-3 flex items-center justify-end gap-1.5 text-2xs text-ink-faint">
        <span>Less</span>
        {INTENSITY_RAMP.map((c) => (
          <div
            key={c}
            className="size-2.5 rounded-xs bg-picked"
            style={{ "--picked": c }}
          />
        ))}
        <span>More</span>
      </div>
    </section>
  );
}
