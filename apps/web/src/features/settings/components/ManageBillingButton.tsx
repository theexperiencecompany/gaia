"use client";

import { ApiError } from "@shared/api";
import { useState } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { pricingApi } from "@/features/pricing/api/pricingApi";
import { toast } from "@/lib/toast";
import { requireSafeUrl } from "@/lib/url-safety";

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
      const portal = await pricingApi.createCustomerPortal();
      const url = requireSafeUrl(portal.url);
      if (tab) {
        tab.opener = null;
        tab.location.href = url;
      } else {
        window.location.href = url;
      }
    } catch (error) {
      tab?.close();
      // The typed client already toasted a failed request.
      if (!(error instanceof ApiError))
        toast.error("Couldn't open the billing portal");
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
