"use client";

import { ProgressBar } from "@heroui/react";
import { ArrowExpand01Icon, ArrowShrink02Icon } from "@icons";
import { AnimatePresence, useReducedMotion } from "motion/react";
import * as m from "motion/react-m";
import { Press } from "@/components/card-kit/press";
import { fillVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { FirstStepRow } from "@/features/first-steps/components/FirstStepRow";
import {
  FIRST_STEPS_ROW_STAGGER_SECONDS,
  FIRST_STEPS_TRANSITION,
  FIRST_STEPS_WIDGET_HIDDEN_ROUTES,
} from "@/features/first-steps/constants";
import { useFirstStepAction } from "@/features/first-steps/hooks/useFirstStepAction";
import { useFirstSteps } from "@/features/first-steps/hooks/useFirstSteps";
import { usePathname } from "@/i18n/navigation";
import { cn } from "@/lib/utils";

/**
 * Floating bottom-right checklist, mounted once in the main layout, with a
 * collapse control (persisted `collapsed` flag) since it overlays the app.
 * The progress bar shows only when collapsed — expanded, the rows already say
 * it. Desktop only: phone widths would cover the composer, so phones get a
 * dashboard card instead.
 */
export function FirstStepsWidget() {
  const pathname = usePathname();
  const {
    steps,
    doneCount,
    totalCount,
    isVisible,
    collapsed,
    toggleCollapsed,
  } = useFirstSteps();
  const runStep = useFirstStepAction("widget");
  const reduceMotion = useReducedMotion();

  const isHiddenRoute = FIRST_STEPS_WIDGET_HIDDEN_ROUTES.some(
    (route) => pathname === route || pathname.startsWith(`${route}/`),
  );
  if (isHiddenRoute || !isVisible) {
    return null;
  }

  const isOpenChat = pathname.startsWith("/c/");
  // At full height it would cover the message box on a laptop.
  const isChat = isOpenChat || pathname === "/c";

  return (
    <aside
      aria-label="First steps"
      className={cn(
        "fixed right-4 z-40 hidden w-64 bg-card floats sm:block",
        // In a chat the message box reaches under it until the page is wide.
        isOpenChat ? "bottom-36 2xl:bottom-4" : "bottom-4",
        // Collapsed it is a single line of content, so it reads as a pill
        // rather than a panel with an empty body.
        collapsed ? "rounded-full px-4 py-2" : "rounded-3xl p-3",
      )}
    >
      <div className="flex items-center gap-3">
        <h3 className="shrink-0 text-sm font-medium text-ink-body">
          First steps
        </h3>

        <AnimatePresence initial={false}>
          {collapsed && (
            <m.div
              key="progress"
              className="min-w-0 flex-1"
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              transition={FIRST_STEPS_TRANSITION}
            >
              <ProgressBar
                aria-label={`${doneCount} of ${totalCount} first steps done`}
                value={doneCount}
                maxValue={totalCount}
                size="sm"
                color="success"
              >
                <ProgressBar.Track
                  className={fillVariants({ fill: "control" })}
                >
                  <ProgressBar.Fill className="transition-[width] duration-500 ease-out" />
                </ProgressBar.Track>
              </ProgressBar>
            </m.div>
          )}
        </AnimatePresence>

        {collapsed ? (
          // Plain art while collapsed: the whole panel is the control (below),
          // and a button inside a button is not valid markup. It is sized to
          // the glyph, not to a button, so the pill can stay short.
          <span className="ml-auto grid size-5 shrink-0 place-items-center">
            <ArrowExpand01Icon className="size-4" />
          </span>
        ) : (
          <GaiaButton
            isIconOnly
            size="sm"
            variant="ghost"
            tone="muted"
            className="ml-auto cursor-pointer"
            aria-expanded
            aria-label="Collapse first steps"
            onPress={toggleCollapsed}
          >
            <ArrowShrink02Icon className="size-4" />
          </GaiaButton>
        )}
      </div>

      {/* The collapse rides on `grid-template-rows: 0fr -> 1fr`, not on height:
          animating height forces the browser to re-lay-out every frame, and
          `react-doctor/no-layout-property-animation` rejects it. The rows stay
          mounted and are made inert instead of unmounted, so the grid has a
          measured row to interpolate against. */}
      <div
        className={cn(
          "grid transition-[grid-template-rows] duration-200 ease-out motion-reduce:transition-none",
          collapsed ? "grid-rows-[0fr]" : "grid-rows-[1fr]",
        )}
      >
        {/* `inert` blocks focus and pointer, `aria-hidden` takes the rows out
            of the accessibility tree. Paired deliberately: alone, `aria-hidden`
            would leave focusable buttons announced as nothing, which is the
            ARIA violation it is usually blamed for. */}
        <div
          className="overflow-hidden"
          inert={collapsed || undefined}
          aria-hidden={collapsed || undefined}
        >
          <div className="flex flex-col pt-2">
            {steps.map((step, index) => (
              <m.div
                key={step.key}
                className="min-w-0"
                animate={{ opacity: collapsed ? 0 : 1 }}
                initial={false}
                transition={{
                  ...FIRST_STEPS_TRANSITION,
                  delay:
                    collapsed || reduceMotion
                      ? 0
                      : index * FIRST_STEPS_ROW_STAGGER_SECONDS,
                }}
              >
                <FirstStepRow
                  step={step}
                  onActivate={runStep}
                  isShort={isChat}
                />
              </m.div>
            ))}
          </div>
        </div>
      </div>

      {/* Last child, so it paints over the panel and takes every click without
          any pointer-events juggling. Only mounted while collapsed, where
          nothing underneath it is interactive. */}
      {collapsed && (
        <Press
          aria-label="Expand first steps"
          aria-expanded={false}
          onPress={toggleCollapsed}
          className="absolute inset-0 cursor-pointer rounded-full transition-colors duration-200 hover:bg-tint focus-visible:bg-tint focus-visible:outline-none"
        />
      )}
    </aside>
  );
}
