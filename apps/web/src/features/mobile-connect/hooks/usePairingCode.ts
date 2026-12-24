import { useQuery } from "@tanstack/react-query";
import { mobileConnectApi } from "../api/mobileConnectApi";

const MS_PER_SECOND = 1_000;

/** A single-use sign-in code, replaced as each one expires while the QR is on screen. */
export function usePairingCode() {
  const query = useQuery({
    queryKey: ["mobile-connect", "code"],
    queryFn: mobileConnectApi.createCode,
    refetchInterval: ({ state }) =>
      state.data ? state.data.expires_in * MS_PER_SECOND : false,
    refetchIntervalInBackground: true,
    // A code belongs to the screen that shows it: never reuse one from an earlier visit.
    gcTime: 0,
    staleTime: Number.POSITIVE_INFINITY,
  });

  return {
    code: query.data?.code ?? null,
    isError: query.isError,
    retry: query.refetch,
  };
}
