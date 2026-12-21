"use client";

import { useQuery } from "@tanstack/react-query";
import { pricingApi } from "@/features/pricing/api/pricingApi";

/** This user's charges, newest first. Silent: a failed read leaves the section empty. */
export function usePaymentHistory(enabled: boolean) {
  return useQuery({
    queryKey: ["payment-history"],
    queryFn: () => pricingApi.getPaymentHistory(),
    enabled,
    staleTime: 60_000,
  });
}
