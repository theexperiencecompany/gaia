import { focusManager, QueryClient } from "@tanstack/react-query";
import { AppState } from "react-native";

// React Native has no window to focus: coming back to the app is what counts.
AppState.addEventListener("change", (state) => {
  focusManager.setFocused(state === "active");
});

export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 1,
      staleTime: 15_000,
      refetchOnWindowFocus: false,
    },
  },
});
