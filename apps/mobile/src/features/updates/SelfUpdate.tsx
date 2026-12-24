import { usePathname } from "expo-router";
import * as Updates from "expo-updates";
import { useEffect } from "react";
import { AppState } from "react-native";
import { IS_ON, noteArrival, notePath, updater } from "./self-updater";

/** How often a downloaded version asks whether it may run. */
const ASK_EVERY_MS = 1000;

/** Moves the app to a newly published version by itself, at a moment nobody loses anything. */
export function SelfUpdate() {
  const path = usePathname();
  const { isUpdatePending, downloadedUpdate } = Updates.useUpdates();
  // A rollback to the built-in version has no id, only its date.
  const version =
    isUpdatePending && downloadedUpdate
      ? (downloadedUpdate.updateId ?? downloadedUpdate.createdAt.toISOString())
      : null;

  useEffect(() => {
    notePath(path);
  }, [path]);

  useEffect(() => {
    if (!IS_ON) return;
    void updater.look();
    let wasAway = false;
    const subscription = AppState.addEventListener("change", (state) => {
      if (state === "background") wasAway = true;
      // Back from Face ID or a system sheet is not back from elsewhere.
      if (state !== "active" || !wasAway) return;
      wasAway = false;
      noteArrival();
      void updater.look();
    });
    return () => subscription.remove();
  }, []);

  useEffect(() => {
    if (!IS_ON || !version) return;
    const ask = () => updater.apply(version);
    ask();
    const timer = setInterval(ask, ASK_EVERY_MS);
    const subscription = AppState.addEventListener("change", ask);
    return () => {
      clearInterval(timer);
      subscription.remove();
    };
  }, [version]);

  return null;
}
