/**
 * Full-screen layout wrapper for the onboarding page. Three regions: top
 * progress bar, scrollable content (caller-supplied children), and an
 * optional pinned composer at the bottom. Auto-scrolls the content region
 * to bottom whenever stage- or content-bearing state changes, and again as
 * the content itself grows: chips arrive staggered after the state change,
 * so a scroll taken at the change alone leaves the last row of a tall stage
 * under the composer on a phone.
 */

"use client";

import {
  getProgress,
  PROGRESS_TOTAL_STEPS,
} from "@shared/onboarding/state/derive";
import type { OnboardingState, Stage } from "@shared/onboarding/state/types";
import type { ReactNode } from "react";
import { useEffect, useMemo, useRef, useState } from "react";
import BlurStack, { type BlurLayer } from "@/components/ui/blur-stack";
import { GlowBackdrop } from "@/components/ui/GlowBackdrop";
import { useCurrentUser } from "@/features/auth/hooks/useCurrentUser";
import { useLogout } from "@/features/auth/hooks/useLogout";
import { useIsMobile } from "@/hooks/ui/useMobile";
import { cn } from "@/lib/utils";
import { DevSkipOnboarding } from "./DevSkipOnboarding";
import { OnboardingProgress } from "./OnboardingProgress";

const TOP_BLUR_CONFIG: BlurLayer[] = [
  { blur: 0.5, maskStops: [62.5, 75, 87.5, 100], zIndex: 1 },
  { blur: 1, maskStops: [50, 62.5, 75, 87.5], zIndex: 2 },
  { blur: 2, maskStops: [37.5, 50, 62.5, 75], zIndex: 3 },
  { blur: 4, maskStops: [25, 37.5, 50, 62.5], zIndex: 4 },
  { blur: 8, maskStops: [12.5, 25, 37.5, 50], zIndex: 5 },
  { blur: 16, maskStops: [0, 12.5, 25, 37.5], zIndex: 6 },
  { blur: 32, maskStops: [0, 0, 12.5, 25], zIndex: 7 },
  { blur: 64, maskStops: [0, 0, 0, 12.5], zIndex: 8 },
];

interface OnboardingShellProps {
  state: OnboardingState;
  stage: Stage;
  onRestart: () => void;
  children: ReactNode;
  composer?: ReactNode;
}

function getContentFingerprint(state: OnboardingState, stage: Stage): string {
  return [
    stage,
    state.questionIndex,
    state.selectedNeeds.length,
    state.paidRevealAcked ? 1 : 0,
    state.platformsConfirmed ? 1 : 0,
    state.connectedPlatform ?? "",
  ].join("|");
}

const COMPOSER_GUTTER_PX = 24;
const BOTTOM_BLUR_PX = 96;

export function OnboardingShell({
  state,
  stage,
  onRestart,
  children,
  composer,
}: Readonly<OnboardingShellProps>) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const contentRef = useRef<HTMLDivElement>(null);
  const composerRef = useRef<HTMLDivElement>(null);
  const [composerHeight, setComposerHeight] = useState(0);
  const progressStep = getProgress(state, stage);
  const email = useCurrentUser()?.email;
  const { logout } = useLogout();
  const fingerprint = useMemo(
    () => getContentFingerprint(state, stage),
    [state, stage],
  );

  const hasComposer = !!composer;
  useEffect(() => {
    const el = composerRef.current;
    if (!el) {
      setComposerHeight(0);
      return;
    }
    const update = () => setComposerHeight(el.getBoundingClientRect().height);
    update();
    const obs = new ResizeObserver(update);
    obs.observe(el);
    return () => obs.disconnect();
  }, [hasComposer, stage]);

  // On a desktop the column keeps its bottom in view as a stage grows. On a
  // phone that same scroll yanks the page every time a bubble lands, so the
  // user scrolls themselves there.
  const isMobile = useIsMobile();
  // GAIA being made over fills the screen by itself: nothing arrives below it.
  const fillsScreen = stage === "customise";
  useEffect(() => {
    if (fillsScreen) scrollRef.current?.scrollTo({ top: 0 });
  }, [fillsScreen]);
  useEffect(() => {
    if (isMobile || fillsScreen) return;
    const scroller = scrollRef.current;
    const content = contentRef.current;
    if (!scroller || !content) return;
    const toBottom = () =>
      scroller.scrollTo({ top: scroller.scrollHeight, behavior: "smooth" });
    toBottom();
    const obs = new ResizeObserver(toBottom);
    obs.observe(content);
    return () => obs.disconnect();
  }, [fingerprint, composerHeight, isMobile, fillsScreen]);

  return (
    <div className="fixed inset-0 z-nav flex flex-col bg-sky backdrop-blur-2xl">
      <GlowBackdrop glow="bandsLow" className="opacity-50">
        <div
          aria-hidden
          className="pointer-events-none absolute inset-0 z-0 bg-bands bg-center bg-cover opacity-40"
        />
      </GlowBackdrop>
      <OnboardingProgress
        currentStep={progressStep}
        totalSteps={PROGRESS_TOTAL_STEPS}
        onRestart={onRestart}
        isRestarting={state.isRestarting}
        email={email || undefined}
        onLogout={logout}
      />

      <div
        ref={scrollRef}
        className={cn(
          "relative z-10 flex-1 overflow-y-auto px-4",
          fillsScreen ? "z-30 pt-14" : "pt-20 sm:pt-36",
        )}
      >
        <div
          ref={contentRef}
          className={cn(
            "relative mx-auto w-full",
            fillsScreen ? "max-w-6xl" : "max-w-3xl",
          )}
          style={{
            paddingBottom: fillsScreen
              ? COMPOSER_GUTTER_PX
              : Math.max(composer ? composerHeight : 0, BOTTOM_BLUR_PX) +
                COMPOSER_GUTTER_PX,
          }}
        >
          {children}
        </div>
      </div>

      <BlurStack
        className="pointer-events-none fixed top-0 right-0 left-0 z-20 h-24"
        config={TOP_BLUR_CONFIG}
      />
      <BlurStack className="pointer-events-none fixed right-0 bottom-0 left-0 z-20 h-24" />

      {composer && (
        <div
          ref={composerRef}
          className="fixed inset-x-0 bottom-0 z-30 mx-auto w-full max-w-lg pb-3"
        >
          {composer}
        </div>
      )}

      <DevSkipOnboarding />
    </div>
  );
}
