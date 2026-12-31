"use client";

import { useQuery } from "@tanstack/react-query";
import { useIdleReady } from "@/hooks/useIdleReady";

import { pricingApi } from "../api/pricingApi";

/** The coupon codes the server advertises; a code is null when its setting is unset. */
export function useDiscountCodes() {
  const idleReady = useIdleReady();
  return useQuery({
    queryKey: ["discount-codes"],
    queryFn: () => pricingApi.getDiscountCodes(),
    enabled: idleReady,
    staleTime: 5 * 60 * 1000,
  });
}
