"use client";

import { quietHoursMutation, useQuietHoursDraft } from "@shared/settings";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  preferencesApi,
  quietHoursQuery,
} from "@/features/settings/api/preferencesApi";

/** The user's quiet hours, with a draft while the slider is dragged. */
export function useQuietHours() {
  const qc = useQueryClient();
  const { data: saved } = useQuery(quietHoursQuery());
  // The API layer already tells the user about a failed save.
  const mutation = useMutation(
    quietHoursMutation({ api: preferencesApi, cache: qc }),
  );

  return useQuietHoursDraft(saved, (next, onSettled) =>
    mutation.mutate(next, { onSettled }),
  );
}
