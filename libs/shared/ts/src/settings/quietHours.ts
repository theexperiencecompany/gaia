import { useState } from "react";
import type { QuietHours } from "../api/generated";
import type { PreferencesApi, SettingsCache } from "./ports";
import { settingsKeys } from "./queries";

interface QuietHoursPorts {
  api: Pick<PreferencesApi, "updateQuietHours">;
  cache: SettingsCache;
}

export function quietHoursMutation({ api, cache }: QuietHoursPorts) {
  return {
    // One scope runs saves in order, so an earlier PATCH never lands after a later one.
    scope: { id: settingsKeys.quietHours.join("/") },
    mutationFn: api.updateQuietHours,
    onSuccess: (stored: QuietHours) => {
      cache.setQueryData(settingsKeys.quietHours, stored);
    },
  };
}

/** The window on screen: an unsaved draft over what is stored, dropped once its save settles. */
export function useQuietHoursDraft(
  saved: QuietHours | undefined,
  persist: (next: QuietHours, onSettled: () => void) => void,
) {
  const [draft, setDraft] = useState<QuietHours | null>(null);
  return {
    hours: draft ?? saved ?? null,
    preview: setDraft,
    save: (next: QuietHours) => {
      setDraft(next);
      persist(next, () =>
        setDraft((current) => (current === next ? null : current)),
      );
    },
  };
}
