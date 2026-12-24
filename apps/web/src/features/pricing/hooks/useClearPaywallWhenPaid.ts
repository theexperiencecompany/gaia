"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";

import { useUpgradeModalStore } from "@/stores/upgradeModalStore";

import { subscriptionStatusQuery } from "../api/queries";
import { PAYWALL_STATUS_POLL_MS } from "../constants";
import { useIsPaid } from "./useIsPaid";

/**
 * Takes the paid-only wall down the moment the subscription is real: the wall
 * refuses ordinary closes. Polls while a wall is up or a payment has failed,
 * because either can be settled in another window and the status query does not
 * refetch on focus.
 */
export function useClearPaywallWhenPaid(): void {
  const open = useUpgradeModalStore((state) => state.open);
  const closeModal = useUpgradeModalStore((state) => state.closeModal);
  const { isPaid, isUnknown, paymentFailed } = useIsPaid();
  const isWaiting = !isPaid && (open || paymentFailed);
  const queryClient = useQueryClient();

  useEffect(() => {
    if (open && !isUnknown && isPaid) closeModal({ force: true });
  }, [open, isUnknown, isPaid, closeModal]);

  useEffect(() => {
    if (!isWaiting) return;
    // A poll from an idle tab, so it must not count the user as active.
    const poll = () =>
      void queryClient.prefetchQuery({
        ...subscriptionStatusQuery({ background: true }),
        staleTime: 0,
      });
    const interval = setInterval(poll, PAYWALL_STATUS_POLL_MS);
    return () => clearInterval(interval);
  }, [isWaiting, queryClient]);
}
