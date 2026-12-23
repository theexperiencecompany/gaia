"use client";

import { Chip, ModalBody, Tabs } from "@heroui/react";
import { surfaceVariants } from "@shared/cards/surface";
import type { ReactNode } from "react";
import { chipVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { LinkButton } from "@/components/shared/LinkButton";
import { RaisedButton } from "@/components/ui/raised-button";
import type { Plan } from "../api/pricingApi";
import type { PaywallCopy } from "../constants";
import {
  type CheckoutPhase,
  isCheckoutSettled,
} from "../stores/checkoutOverlayStore";
import { CheckoutConfirming } from "./CheckoutConfirming";
import { PlanFeature } from "./PlanFeature";
import { PricingCards } from "./PricingCards";

interface UpgradeModalPlanPickerProps {
  offerMessage: string | null | undefined;
  discountBanner: ReactNode;
  plans: Plan[];
}

/** Voluntary mode: the full plan picker (monthly/yearly tabs + cards). */
export function UpgradeModalPlanPicker({
  offerMessage,
  discountBanner,
  plans,
}: UpgradeModalPlanPickerProps) {
  return (
    <div className="flex flex-col items-center gap-5 py-8 overflow-y-auto">
      <div className="flex flex-col items-center gap-1.5 text-center">
        <h2 className="font-serif text-5xl font-normal tracking-tight">
          Level Up
        </h2>
        <p className="text-sm font-light text-ink-muted">
          {offerMessage ??
            "You've been doing this manually. Let GAIA handle it."}
        </p>
      </div>

      {discountBanner}

      <div className="w-full flex flex-col items-center px-5">
        <Tabs>
          <Tabs.List aria-label="Billing period">
            <Tabs.Tab id="monthly">
              Monthly
              <Tabs.Indicator />
            </Tabs.Tab>
            <Tabs.Tab id="yearly">
              <div className="flex items-center gap-2">
                Yearly
                <Chip
                  color="accent"
                  size="sm"
                  variant="primary"
                  className={chipVariants({ isSelected: true })}
                >
                  <Chip.Label className="text-xs font-medium">
                    2 months free
                  </Chip.Label>
                </Chip>
              </div>
              <Tabs.Indicator />
            </Tabs.Tab>
          </Tabs.List>
          <Tabs.Panel id="monthly">
            <p className="mt-3 mb-4 text-center text-xs text-ink-ghost">
              Secure payment · Cancel anytime
            </p>
            <PricingCards durationIsMonth initialPlans={plans} hideEnterprise />
          </Tabs.Panel>
          <Tabs.Panel id="yearly">
            <p className="mt-3 mb-4 text-center text-xs text-ink-ghost">
              Secure payment · Cancel anytime
            </p>
            <PricingCards initialPlans={plans} hideEnterprise />
          </Tabs.Panel>
        </Tabs>
      </div>
    </div>
  );
}

interface UpgradeModalOfferProps {
  offerMessage: string | null | undefined;
  discountBanner: ReactNode;
  copy: PaywallCopy;
  proPlan: Plan | undefined;
  isConfirming: boolean;
  checkoutPhase: CheckoutPhase;
  onSubscribe: () => void;
  onLogout: () => void;
}

/** Enforcement mode: a compact wall around a single monthly Pro CTA, with the plans page as its way out. */
export function UpgradeModalOffer({
  offerMessage,
  discountBanner,
  copy,
  proPlan,
  isConfirming,
  checkoutPhase,
  onSubscribe,
  onLogout,
}: UpgradeModalOfferProps) {
  return (
    <ModalBody>
      <div className="mb-2 flex flex-col items-center gap-1.5 text-center">
        <h2 className="font-serif text-4xl font-normal tracking-tight">
          {copy.heading}
        </h2>
        <p className="text-sm font-light text-ink-muted">
          {offerMessage ?? copy.body}
        </p>
      </div>

      {discountBanner}

      {proPlan && (
        <div className={surfaceVariants({ tone: "panel" })}>
          <div className="flex flex-col gap-2">
            {proPlan.features.map((feature) => (
              <div
                key={feature}
                className="flex items-start gap-2 text-sm font-light"
              >
                <span className="mt-1.5 size-1 shrink-0 rounded-full bg-accent" />
                <PlanFeature feature={feature} />
              </div>
            ))}
          </div>
        </div>
      )}

      {isConfirming ? (
        <CheckoutConfirming isLate={checkoutPhase === "timeout"} />
      ) : (
        <RaisedButton
          className="w-full"
          onClick={onSubscribe}
          disabled={!isCheckoutSettled(checkoutPhase)}
        >
          {isCheckoutSettled(checkoutPhase)
            ? copy.subscribeCta
            : "Opening checkout..."}
        </RaisedButton>
      )}

      <div className="mx-auto mt-1 flex items-center gap-4">
        <LinkButton
          href="/pricing"
          variant="text"
          size="sm"
          tone="faint"
          hoverTone="body"
          inset="none"
          className="text-xs data-[hover=true]:underline"
        >
          See all plans
        </LinkButton>
        <GaiaButton
          variant="text"
          size="sm"
          tone="faint"
          hoverTone="body"
          inset="none"
          className="text-xs data-[hover=true]:underline"
          onPress={() => onLogout()}
        >
          Log out
        </GaiaButton>
      </div>
    </ModalBody>
  );
}
