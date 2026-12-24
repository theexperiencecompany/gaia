"use client";

import { surfaceVariants } from "@shared/cards/surface";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { useUpgradeModalStore } from "@/stores/upgradeModalStore";
import { usePopupCheckout } from "../hooks/usePopupCheckout";

/**
 * The paid-only wall in the desktop popup. Can't use `UpgradeModal` — the
 * composer window is a 420x48 frameless capsule too small for a full-viewport
 * backdrop — so it renders inline in the feed window instead.
 *
 * State arrives over the popup's BroadcastChannel (`sync.ts`) and is cleared
 * by `useClearPaywallWhenPaid` in `AssistantPopup`.
 */
export default function PopupPaywallNotice() {
  const open = useUpgradeModalStore((s) => s.open);
  const offer = useUpgradeModalStore((s) => s.offer);
  const { openCheckout, isOpeningCheckout } = usePopupCheckout();

  if (!open) return null;

  return (
    <div className={surfaceVariants({ className: "flex flex-col gap-3" })}>
      <div className="flex flex-col gap-1">
        <p className="font-medium text-sm text-ink">GAIA is paid only</p>
        <p className="text-xs text-ink-muted">
          {offer?.message ??
            "Subscribe to GAIA Pro to keep chatting from the popup."}
        </p>
      </div>

      {offer?.discountCode && (
        <p className="text-success text-xs">
          Use code <span className="font-semibold">{offer.discountCode}</span>{" "}
          at checkout.
        </p>
      )}

      <GaiaButton
        shape="pill"
        size="sm"
        className="font-medium"
        isPending={isOpeningCheckout}
        onPress={() => void openCheckout()}
        variant="primary"
      >
        Subscribe in your browser
      </GaiaButton>
    </div>
  );
}
