"use client";

import type { ReactNode } from "react";

import { LazyLoginModal } from "@/features/auth/components/LazyLoginModal";
import { HeroUIProvider } from "@/layouts/HeroUIProvider";
import QueryProvider from "@/layouts/QueryProvider";
import { useThemeSync } from "@/lib/theme/theme";

/**
 * What every page needs but the sign-in card: the public site mounts it as it is, the app through
 * RootProviders. HeroUIProvider and QueryProvider sit above the layouts' own reads.
 * The login window stays outside any LazyMotionProvider: HeroUI's Modal throws under LazyMotion strict.
 */
export default function SiteProviders({
  children,
}: Readonly<{ children: ReactNode }>) {
  useThemeSync();

  return (
    <HeroUIProvider>
      <QueryProvider>
        {children}
        <LazyLoginModal />
      </QueryProvider>
    </HeroUIProvider>
  );
}
