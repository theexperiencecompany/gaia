"use client";

import { useRouter } from "@/i18n/navigation";
import type { UpgradeModalOptions } from "@/stores/upgradeModal.types";
import { useUpgradeModalStore } from "@/stores/upgradeModalStore";

import { PLAN_PAGE_PATH } from "../constants";
import { useIsPaid } from "./useIsPaid";

/** What a paywall button does for this person: a failed payment is fixed on the plan page, anyone else picks a plan. */
export function usePaywallAction(): (options: UpgradeModalOptions) => void {
  const router = useRouter();
  const { paymentFailed } = useIsPaid();
  const openModal = useUpgradeModalStore((s) => s.openModal);

  return (options) => {
    if (paymentFailed) router.push(PLAN_PAGE_PATH);
    else openModal(undefined, options);
  };
}
