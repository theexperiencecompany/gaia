"use client";

import { useState } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { pricingApi } from "@/features/pricing/api/pricingApi";

interface ManageBillingButtonProps {
  /** Full-width in the actions stack; compact inside the billing section. */
  fullWidth?: boolean;
}

/** Opens the hosted billing portal (invoices, payment method, cancel, reactivation). */
export function ManageBillingButton({ fullWidth }: ManageBillingButtonProps) {
  const [isOpening, setIsOpening] = useState(false);

  const openPortal = async () => {
    // Reserve the tab inside the click's activation window: a window.open
    // after the awaited request can be popup-blocked once activation expires.
    const tab = window.open("", "_blank", "noopener,noreferrer");
    setIsOpening(true);
    try {
      const { url } = await pricingApi.createCustomerPortal();
      if (tab) {
        tab.location.href = url;
      } else {
        window.open(url, "_blank", "noopener,noreferrer");
      }
    } catch {
      // The typed client already toasted the failure.
      tab?.close();
    } finally {
      setIsOpening(false);
    }
  };

  return (
    <GaiaButton
      variant="accent-soft"
      size="sm"
      className={fullWidth ? "w-full" : undefined}
      isPending={isOpening}
      onPress={openPortal}
    >
      Manage billing
    </GaiaButton>
  );
}
