"use client";

import { useState } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { pricingApi } from "@/features/pricing/api/pricingApi";

interface ManageBillingButtonProps {
  /** Full-width in the actions stack; compact inside the billing section. */
  fullWidth?: boolean;
  /** Names the job when the portal is opened for one. */
  label?: string;
}

/** Opens the hosted billing portal (invoices, payment method, cancel, reactivation). */
export function ManageBillingButton({
  fullWidth,
  label = "Manage billing",
}: Readonly<ManageBillingButtonProps>) {
  const [isOpening, setIsOpening] = useState(false);

  const openPortal = async () => {
    // Reserve the tab inside the click's activation window (a post-await
    // window.open can be popup-blocked). No noopener: it severs the handle;
    // opener is cleared below before external navigation.
    const tab = window.open("", "_blank");
    setIsOpening(true);
    try {
      const { url } = await pricingApi.createCustomerPortal();
      if (tab) {
        tab.opener = null;
        tab.location.href = url;
      } else {
        window.location.href = url;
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
      variant="default-soft"
      size="sm"
      className={fullWidth ? "w-full" : undefined}
      isPending={isOpening}
      onPress={openPortal}
    >
      {label}
    </GaiaButton>
  );
}
