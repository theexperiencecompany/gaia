"use client";

// Subpath, not the package barrel: the barrel drags recharts + react-markdown +
// react-syntax-highlighter + react-day-picker onto every route that has
// these providers. The heavy OpenUI components load separately in chat. See theme.ts.
import { ThemeProvider } from "@openuidev/react-ui/ThemeProvider";
import dynamic from "next/dynamic";
import type { ReactNode } from "react";

import { gaiaOpenUITheme } from "@/config/openui/theme";
import { HeroUIProvider } from "@/layouts/HeroUIProvider";
import QueryProvider from "@/layouts/QueryProvider";
import { useThemeSync } from "@/lib/theme/theme";

const LoginModal = dynamic(
  () => import("@/features/auth/components/LoginModal"),
  { ssr: false },
);

/**
 * What every page needs but the sign-in card: each route group's layout mounts it, so the
 * card never downloads it. HeroUIProvider and QueryProvider sit above the layouts' own reads.
 * LoginModal stays outside any LazyMotionProvider: HeroUI's Modal throws under LazyMotion strict.
 */
export default function RootProviders({
  children,
}: Readonly<{ children: ReactNode }>) {
  useThemeSync();

  return (
    <HeroUIProvider>
      <QueryProvider>
        {/* OpenUI (`@openuidev/react-ui`) components render inside chat and the
            dev playground; ThemeProvider injects the GAIA-mapped `--openui-*`
            tokens and provides the theme context they require. */}
        <ThemeProvider mode="dark" darkTheme={gaiaOpenUITheme}>
          {children}
        </ThemeProvider>
        <LoginModal />
      </QueryProvider>
    </HeroUIProvider>
  );
}
