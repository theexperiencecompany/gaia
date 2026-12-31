"use client";

import { type ReactNode, Suspense, useState } from "react";
import { ElectronRouteGuard } from "@/components/electron/ElectronRouteGuard";
import KeyboardShortcutsProvider from "@/components/providers/KeyboardShortcutsProvider";
import { useCalendarChangesWebSocket } from "@/features/calendar/hooks/useCalendarChangesWebSocket";
import { useDesktopToolRequests } from "@/features/chat/hooks/useDesktopToolRequests";
import { useIntegrationStatusWebSocket } from "@/features/integrations/hooks/useIntegrationStatusWebSocket";
import LazyMotionProvider from "@/features/landing/components/LazyMotionProvider";
import { useNotifications } from "@/features/notification/hooks/useNotifications";
import { useNotificationWebSocket } from "@/features/notification/hooks/useNotificationWebSocket";
import { useAppSessionEnabled } from "@/features/pricing/hooks/useEntitlement";
import { useTodoWorkflowGlobalListener } from "@/features/todo/hooks/useTodoWorkflowGlobalListener";
import useAxiosInterceptor from "@/hooks/api/useAxiosInterceptor";
import GlobalAuth from "@/hooks/providers/GlobalAuth";
import GlobalInterceptor from "@/hooks/providers/GlobalInterceptor";
import { useDesktopUpdatedToast } from "@/hooks/useDesktopUpdatedToast";
import { useIdleReady } from "@/hooks/useIdleReady";
import { clientLazy } from "@/lib/clientLazy";
import { useWebSocketConnection } from "@/lib/websocket/useWebSocketConnection";
import { useIntegrationModalOpen } from "@/stores/uiStore";

const Toaster = clientLazy(() =>
  import("@/components/ui/Toaster").then((m) => ({ default: m.Toaster })),
);

const GlobalIntegrationModal = clientLazy(() =>
  import("@/features/integrations/components/GlobalIntegrationModal").then(
    (m) => ({ default: m.GlobalIntegrationModal }),
  ),
);

/**
 * The signed-in app's background requests: realtime sockets and notifications.
 * All of them are paid-only, so they mount only once the
 * plan is read and allows them; an unpaid account on /onboarding fires none.
 */
function PaidSessionEffects() {
  const idleReady = useIdleReady();

  // Initialize global WebSocket connection
  useWebSocketConnection();

  // Warm the notification query cache at browser idle so boot stays lean
  useNotifications({ limit: 100, enabled: idleReady });

  // Subscribe to notification events — writes the shared query cache
  useNotificationWebSocket();

  // Subscribe to workflow generation events — updates todo store globally
  useTodoWorkflowGlobalListener();

  // Calendar edits made anywhere (this page, another tab, GAIA's agent) re-read the cached events
  useCalendarChangesWebSocket();

  // Integration and tool changes (the composer's slash commands included) refresh on any page
  useIntegrationStatusWebSocket();

  // In the desktop app, run the agent's desktop tool requests (screenshot, clipboard, apps)
  useDesktopToolRequests();

  return null;
}

/** Loads GlobalIntegrationModal's chunk only once the user opens it. */
function LazyGlobalIntegrationModal() {
  const isOpen = useIntegrationModalOpen();
  const [hasOpened, setHasOpened] = useState(false);
  if (isOpen && !hasOpened) setHasOpened(true);
  return hasOpened ? <GlobalIntegrationModal /> : null;
}

/** Isolates session/route gating so ProvidersLayout itself never re-renders on navigation. */
function SessionEffectsGate() {
  const appSessionEnabled = useAppSessionEnabled();
  useDesktopUpdatedToast(appSessionEnabled);
  if (!appSessionEnabled) return null;
  return (
    <>
      <PaidSessionEffects />
      <LazyGlobalIntegrationModal />
    </>
  );
}

export default function ProvidersLayout({
  children,
}: Readonly<{ children: ReactNode }>) {
  // App-shell-only API error handling. Surfaces toasts for 5xx/429/403
  // and auto-opens the login modal on 401. Landing pages mount neither.
  useAxiosInterceptor();

  return (
    <>
      {/* Keep Toaster outside LazyMotion: sileo uses motion.* internally. */}
      <Toaster position="top-right" />
      <LazyMotionProvider>
        {/** biome-ignore lint/complexity/noUselessFragments: needs empty component */}
        <Suspense fallback={<></>}>
          <GlobalAuth />
          {/* Reads the URL: outside a Suspense boundary it would keep every app page from prerendering. */}
          <GlobalInterceptor />
        </Suspense>
        <SessionEffectsGate />
        <ElectronRouteGuard>
          <KeyboardShortcutsProvider>
            {/** biome-ignore lint/complexity/noUselessFragments: needs empty component */}
            <Suspense fallback={<></>}>{children}</Suspense>
          </KeyboardShortcutsProvider>
        </ElectronRouteGuard>
      </LazyMotionProvider>
    </>
  );
}
