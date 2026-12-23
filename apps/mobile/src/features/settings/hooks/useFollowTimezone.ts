import { getUserTimezone } from "@gaia/shared/api/timezone";
import { useQueryClient } from "@tanstack/react-query";
import * as SecureStore from "expo-secure-store";
import { useEffect } from "react";
import { AppState } from "react-native";
import { toast } from "sonner-native";
import { accountQuery, profileApi } from "../settings-api";

/** The phone timezone last acted on, so an undone switch is not made again until the phone moves. */
const HANDLED_KEY = "timezone.handled";

const placeName = (timezone: string) =>
  timezone.split("/").at(-1)?.replaceAll("_", " ") ?? timezone;

/** Keep the account on the phone's timezone while signed in, saying so and offering the old one back. */
export function useFollowTimezone(isSignedIn: boolean): void {
  const cache = useQueryClient();
  useEffect(() => {
    if (!isSignedIn) return;

    const switchTo = async (timezone: string) => {
      await profileApi.updateTimezone(timezone);
      await cache.invalidateQueries({ queryKey: accountQuery.queryKey });
    };
    const follow = async () => {
      const here = getUserTimezone();
      if ((await SecureStore.getItemAsync(HANDLED_KEY)) === here) return;
      const { timezone: before } = await cache.fetchQuery(accountQuery);
      if (before !== here) await switchTo(here);
      await SecureStore.setItemAsync(HANDLED_KEY, here);
      if (before && before !== here)
        toast(`Now on ${placeName(here)} time`, {
          action: { label: "Undo", onClick: () => void switchTo(before) },
        });
    };
    const run = () =>
      void follow().catch((error: unknown) =>
        console.warn("[timezone] could not follow the phone:", error),
      );

    run();
    const subscription = AppState.addEventListener("change", (state) => {
      if (state === "active") run();
    });
    return () => subscription.remove();
  }, [isSignedIn, cache]);
}
