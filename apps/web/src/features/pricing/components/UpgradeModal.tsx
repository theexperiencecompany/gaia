"use client";

import { Modal } from "@heroui/react";
import { Tag01Icon } from "@icons";
import { toneVariants } from "@shared/cards/tone";
import {
  fillVariants,
  modalVariants,
} from "@/components/shared/controlVariants";
import { useUpgradeModal } from "../hooks/useUpgradeModal";
import { UpgradeModalOffer, UpgradeModalPlanPicker } from "./UpgradeModalModes";
import { UpgradeModalPaymentFailed } from "./UpgradeModalPaymentFailed";

interface DiscountBannerProps {
  discountCode: string | null | undefined;
  discountPercent: number | null | undefined;
}

export function DiscountBanner({
  discountCode,
  discountPercent,
}: Readonly<DiscountBannerProps>) {
  if (!discountCode) return null;

  return (
    <div className="flex items-center gap-2.5 rounded-2xl bg-success-soft px-4 py-2.5 text-success">
      <Tag01Icon width={18} height={18} aria-hidden />
      <p className="text-sm font-normal">
        {discountPercent ? (
          <>
            <span className="font-semibold">{discountPercent}% off</span> is
            applied with <span className="font-semibold">{discountCode}</span>.
            The prices below are yours.
          </>
        ) : (
          <>
            Use code <span className="font-semibold">{discountCode}</span> at
            checkout.
          </>
        )}
      </p>
    </div>
  );
}

/**
 * The one Pro upsell surface, in both of its modes (see `upgradeModalStore`).
 *
 * Enforcement mode is a compact, undismissable wall around a single monthly
 * Pro CTA — the user cannot proceed, so a plan picker would only be noise.
 * Voluntary mode is the full plan picker (monthly/yearly tabs + cards), since
 * a user who opened this themselves is here to choose.
 */
export function UpgradeModal() {
  const {
    open,
    offerMessage,
    discountCode,
    discountPercent,
    dismissible,
    closeModal,
    plans,
    proPlan,
    copy,
    isConfirming,
    checkoutPhase,
    handleSubscribe,
    logout,
    paymentFailed,
    isHidden,
  } = useUpgradeModal();

  if (isHidden) return null;

  // Whatever opened it, someone with a failed payment is never shown plans to buy.
  const showsPlans = dismissible && !paymentFailed;

  const discountBanner = (
    <DiscountBanner
      discountCode={discountCode}
      discountPercent={discountPercent}
    />
  );

  return (
    <Modal
      isOpen={open}
      onOpenChange={(isOpen) => {
        if (!isOpen && dismissible) closeModal();
      }}
    >
      <Modal.Backdrop
        variant="blur"
        isDismissable={dismissible}
        isKeyboardDismissDisabled={!dismissible}
      >
        <Modal.Container
          size={showsPlans ? "full" : "lg"}
          className={showsPlans ? "overflow-hidden" : undefined}
        >
          <Modal.Dialog
            className={modalVariants({
              size: showsPlans ? undefined : "xl",
              className: `outline-none${showsPlans ? "" : " p-4"}`,
            })}
          >
            {dismissible && (
              <Modal.CloseTrigger
                aria-label="Close"
                className={fillVariants({
                  hoverFill: "tint",
                  className: toneVariants({
                    interactive: true,
                    className: "top-3 right-3",
                  }),
                })}
              />
            )}
            {showsPlans ? (
              <UpgradeModalPlanPicker
                offerMessage={offerMessage}
                discountBanner={discountBanner}
                plans={plans}
              />
            ) : paymentFailed ? (
              <UpgradeModalPaymentFailed
                copy={copy}
                onFix={handleSubscribe}
                onLogout={logout}
              />
            ) : (
              <UpgradeModalOffer
                offerMessage={offerMessage}
                discountBanner={discountBanner}
                copy={copy}
                proPlan={proPlan}
                isConfirming={isConfirming}
                checkoutPhase={checkoutPhase}
                onSubscribe={handleSubscribe}
                onLogout={logout}
              />
            )}
          </Modal.Dialog>
        </Modal.Container>
      </Modal.Backdrop>
    </Modal>
  );
}
