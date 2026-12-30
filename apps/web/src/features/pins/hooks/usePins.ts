import { useQuery } from "@tanstack/react-query";
import { useCallback } from "react";

import type { PinCardProps } from "@/types/features/pinTypes";

import { pinsApi } from "../api/pinsApi";

const PINS_QUERY_KEY = ["pins"] as const;
const EMPTY_PINS: PinCardProps[] = [];

export const usePins = () => {
  const { data, isLoading, error, refetch } = useQuery({
    queryKey: PINS_QUERY_KEY,
    queryFn: () => pinsApi.fetchPins(),
    staleTime: 60_000,
  });

  const fetchPins = useCallback(async () => {
    await refetch();
  }, [refetch]);

  return {
    pins: data ?? EMPTY_PINS,
    loading: isLoading,
    error: error instanceof Error ? error.message : null,
    fetchPins,
  };
};
