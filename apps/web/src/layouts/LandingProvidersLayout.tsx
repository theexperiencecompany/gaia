"use client";

import { type ReactNode, Suspense } from "react";

import { Toaster } from "@/components/ui/Toaster";
import { SessionHintGateProvider } from "@/features/auth/hooks/useCurrentUser";
import GlobalAuth from "@/hooks/providers/GlobalAuth";
import GlobalInterceptor from "@/hooks/providers/GlobalInterceptor";
import RootProviders from "@/layouts/RootProviders";

/**
 * Lightweight provider tree for landing/marketing pages: RootProviders, plus
 * GlobalAuth, GlobalInterceptor, and Toaster. Intentionally excludes app-only concerns: interceptor toasts,
 * notifications/websocket, GlobalIntegrationModal, ElectronRouteGuard, KeyboardShortcutsProvider.
 * Every reader of the current user below asks /me only for a browser that may be signed in.
 */
export default function LandingProvidersLayout({
  children,
}: Readonly<{
  children: ReactNode;
}>) {
  return (
    <RootProviders>
      <SessionHintGateProvider value>
        {/** biome-ignore lint/complexity/noUselessFragments: needs empty component */}
        <Suspense fallback={<></>}>
          <GlobalAuth />
        </Suspense>
        {/* GlobalInterceptor reads useSearchParams() (via useOAuthSuccessToast) —
          it MUST be inside a Suspense boundary, otherwise it deopts the whole
          statically-generated page to client-side rendering (the hero + every
          section vanish from the SSR HTML, killing LCP). */}
        <Suspense fallback={null}>
          <GlobalInterceptor />
        </Suspense>
        <Toaster position="bottom-right" />
        {children}
      </SessionHintGateProvider>
    </RootProviders>
  );
}
