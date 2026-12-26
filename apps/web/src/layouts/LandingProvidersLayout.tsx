"use client";

import dynamic from "next/dynamic";
import type { ReactNode } from "react";

import { SessionHintGateProvider } from "@/features/auth/hooks/useCurrentUser";
import SiteProviders from "@/layouts/SiteProviders";

/** After the page: it draws nothing at first, and its toasts bring HeroUI's buttons and the API client. */
const LandingBackground = dynamic(() => import("./LandingBackground"), {
  ssr: false,
});

/**
 * Lightweight provider tree for landing/marketing pages. Intentionally excludes app-only concerns: interceptor toasts,
 * notifications/websocket, GlobalIntegrationModal, ElectronRouteGuard, KeyboardShortcutsProvider.
 * Every reader of the current user below asks /me only for a browser that may be signed in.
 */
export default function LandingProvidersLayout({
  children,
}: Readonly<{
  children: ReactNode;
}>) {
  return (
    <SiteProviders>
      <SessionHintGateProvider value>
        <LandingBackground />
        {children}
      </SessionHintGateProvider>
    </SiteProviders>
  );
}
