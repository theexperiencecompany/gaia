"use client";

import { Popover, ProgressCircle } from "@heroui/react";
import { useState } from "react";
import { overlayVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { FirstStepRow } from "@/features/first-steps/components/FirstStepRow";
import { FIRST_STEPS_DASHBOARD_ROUTE } from "@/features/first-steps/constants";
import { useFirstStepAction } from "@/features/first-steps/hooks/useFirstStepAction";
import { useFirstSteps } from "@/features/first-steps/hooks/useFirstSteps";
import { usePathname } from "@/i18n/navigation";

/** The checklist in the app's top bar: how far it is, opening to its steps. Gone once every step is done. */
export function FirstStepsMenu() {
  const pathname = usePathname();
  const { steps, doneCount, totalCount, isVisible } = useFirstSteps();
  const runStep = useFirstStepAction("widget");
  const [isOpen, setIsOpen] = useState(false);

  if (!isVisible || pathname === FIRST_STEPS_DASHBOARD_ROUTE) return null;

  return (
    <Popover isOpen={isOpen} onOpenChange={setIsOpen}>
      <GaiaButton
        variant="ghost"
        size="sm"
        tone="muted"
        className="mr-1 ml-2 shrink-0"
        aria-label={`First steps, ${doneCount} of ${totalCount} done`}
      >
        <ProgressCircle
          aria-hidden
          value={doneCount}
          maxValue={totalCount}
          size="sm"
          color="success"
        >
          <ProgressCircle.Track width={16} height={16}>
            <ProgressCircle.TrackCircle />
            <ProgressCircle.FillCircle />
          </ProgressCircle.Track>
        </ProgressCircle>
        <span className="max-sm:hidden">First steps</span>
      </GaiaButton>
      <Popover.Content
        placement="bottom end"
        className={overlayVariants({ className: "w-72" })}
      >
        <Popover.Dialog aria-label="First steps" className="p-2">
          {steps.map((step) => (
            <FirstStepRow
              key={step.key}
              step={step}
              onActivate={(picked) => {
                setIsOpen(false);
                runStep(picked);
              }}
            />
          ))}
        </Popover.Dialog>
      </Popover.Content>
    </Popover>
  );
}
