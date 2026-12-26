import { StatusBar } from "expo-status-bar";
import type { ReactNode } from "react";
import { ScopedTheme } from "uniwind";

/** A screen that is dark in both themes, clock and glass included: it sits over a picture of its own. */
export function AlwaysDark({ children }: { children: ReactNode }) {
  return (
    <ScopedTheme theme="dark">
      <StatusBar style="light" />
      {children}
    </ScopedTheme>
  );
}
