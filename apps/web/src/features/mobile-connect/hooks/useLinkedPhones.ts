import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { mobileConnectApi } from "../api/mobileConnectApi";
import { LINK_POLL_MS } from "../constants";

const linkedPhonesKey = ["mobile-connect", "phones"] as const;

/** The phones signed in to this account, polled until there are more than waitingPast. */
export function useLinkedPhones({ waitingPast }: { waitingPast: number }) {
  const queryClient = useQueryClient();

  const query = useQuery({
    queryKey: linkedPhonesKey,
    queryFn: async () => (await mobileConnectApi.listPhones()).devices,
    refetchInterval: ({ state }) =>
      state.data && state.data.length <= waitingPast ? LINK_POLL_MS : false,
  });

  const unlink = useMutation({
    mutationFn: mobileConnectApi.unlink,
    onSettled: () =>
      queryClient.invalidateQueries({ queryKey: linkedPhonesKey }),
  });

  return {
    phones: query.data ?? [],
    isLoading: query.isLoading,
    isError: query.isError,
    refetch: query.refetch,
    unlink: unlink.mutate,
    unlinkingId: unlink.isPending ? unlink.variables : null,
  };
}
