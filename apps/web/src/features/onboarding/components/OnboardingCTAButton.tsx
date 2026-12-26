"use client";

import { CircleArrowRight02Icon } from "@icons";
import type { ComponentProps, ReactNode } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";

interface OnboardingCTAButtonProps
  extends Omit<ComponentProps<typeof GaiaButton>, "children"> {
  children: ReactNode;
}

/** The one button that moves an onboarding stage on. */
export function OnboardingCTAButton({
  children,
  ...props
}: Readonly<OnboardingCTAButtonProps>) {
  return (
    <GaiaButton {...props}>
      {children}
      <CircleArrowRight02Icon className="size-4" />
    </GaiaButton>
  );
}
