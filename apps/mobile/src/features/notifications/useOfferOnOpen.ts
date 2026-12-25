import { useIsFocused } from "expo-router";
import { useEffect, useState } from "react";
import { AppState, Keyboard } from "react-native";
import { notificationOffer } from "./offer";

/** Long enough for the chat to be seen before anything covers it. */
const SETTLE_MS = 1500;

/**
 * Offer notifications once the chat has been in front, still, for a moment. A screen or a system
 * sheet over it (a sign-in link's question, Apple's payment sheet) starts the wait again.
 */
export function useOfferOnOpen(isStill: boolean): void {
  const isFocused = useIsFocused();
  const [isActive, setIsActive] = useState(AppState.currentState === "active");
  useEffect(() => {
    const subscription = AppState.addEventListener("change", (state) =>
      setIsActive(state === "active"),
    );
    return () => subscription.remove();
  }, []);

  const isReady = isStill && isFocused && isActive;
  useEffect(() => {
    if (!isReady) return;
    const timer = setTimeout(() => {
      // Never over someone who is typing: the next opening asks.
      if (Keyboard.isVisible()) return;
      notificationOffer
        .offerOnOpen()
        .catch((error: unknown) =>
          console.warn("[notifications] could not be offered:", error),
        );
    }, SETTLE_MS);
    return () => clearTimeout(timer);
  }, [isReady]);
}
