"use client";

// Subpath, not the package barrel: the barrel drags recharts + react-markdown +
// react-syntax-highlighter + react-day-picker onto every route that has
// these providers. The heavy OpenUI components load separately in chat. See theme.ts.
import { ThemeProvider } from "@openuidev/react-ui/ThemeProvider";
import type { ReactNode } from "react";

import { gaiaOpenUITheme } from "@/config/openui/theme";
import SiteProviders from "@/layouts/SiteProviders";

/**
 * SiteProviders, plus the theme OpenUI (`@openuidev/react-ui`) components need: they render inside
 * chat, artifacts and the dev playground, never on the public site.
 */
export default function RootProviders({
  children,
}: Readonly<{ children: ReactNode }>) {
  return (
    <SiteProviders>
      <ThemeProvider mode="dark" darkTheme={gaiaOpenUITheme}>
        {children}
      </ThemeProvider>
    </SiteProviders>
  );
}
