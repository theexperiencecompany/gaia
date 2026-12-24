import {
  quietHoursMutation,
  quietHoursOptions,
  useQuietHoursDraft,
} from "@gaia/shared/settings";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner-native";
import { preferencesApi } from "../settings-api";

export function useQuietHours() {
  const cache = useQueryClient();
  const query = useQuery(quietHoursOptions(preferencesApi));
  const { mutate } = useMutation(
    quietHoursMutation({ api: preferencesApi, cache }),
  );
  const { hours, save } = useQuietHoursDraft(query.data, (next, onSettled) =>
    mutate(next, {
      onSettled,
      onError: () => toast.error("Couldn't save your quiet hours"),
    }),
  );
  return { ...query, hours, save };
}
