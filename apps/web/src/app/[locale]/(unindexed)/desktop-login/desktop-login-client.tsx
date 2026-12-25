"use client";

import type { DesktopServerFormReason } from "@shared/desktop-tools";
import type { ServerHost } from "@shared/sign-in/host.types";
import type { Ways } from "@shared/sign-in/way-in";
import { RedirectType, redirect, useRouter } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import { authApi } from "@/features/auth/api/authApi";
import { GaiaCard } from "@/features/auth/components/GaiaCard";
import { StillCard } from "@/features/auth/components/StillCard";
import {
  DESKTOP_LOGIN_PATH,
  LOGIN_PATH,
  SIGN_IN_FAILED,
} from "@/features/auth/constants";
import { useElectron } from "@/hooks/useElectron";
import { track } from "@/lib/analytics";
import { apiBaseUrl } from "@/lib/api/client";
import { getElectronAPI } from "@/lib/electron/api";

const AFTER_SIGN_IN = "/c";
const NOT_IN_APP = "Open this page in the GAIA desktop app.";

interface DesktopLoginClientProps {
  /** True when a self-hosted server (AUTH_MODE=local) serves this page: the
   * desktop app loaded the server itself, which signs in at its own /login. */
  isSelfHosted: boolean;
  /** Why the desktop app opened this page on its server form (tray or a
   * failed server load), or null for a normal launch. */
  serverFormReason: DesktopServerFormReason | null;
  /** They are back from a browser sign-in that did not work. */
  hasFailed: boolean;
}

/**
 * The desktop app's login on the web. The app signs people in itself since 0.11;
 * this page is for older installs, for the server form, and for when the app's own
 * page fails. Google opens in the system browser and comes back by deep link.
 */
export function DesktopLoginClient({
  isSelfHosted,
  serverFormReason,
  hasFailed,
}: Readonly<DesktopLoginClientProps>) {
  const { isElectron, openExternal, signalReady } = useElectron();
  const router = useRouter();
  const [status, setStatus] = useState<"here" | "signed-in" | "signed-out">(
    "here",
  );
  const asksForServer = serverFormReason !== null;
  /** The server the app runs on, null on GAIA Cloud, undefined until the app has said. */
  const [origin, setOrigin] = useState<string | null>();

  useEffect(() => {
    if (!asksForServer) return;
    let cancelled = false;
    getElectronAPI()
      ?.getDesktopSettings()
      .then(({ settings }) => {
        if (!cancelled) setOrigin(settings.selfHostOrigin);
      })
      .catch((error: unknown) => {
        console.error("Failed to read the desktop settings:", error);
      });
    return () => {
      cancelled = true;
    };
  }, [asksForServer]);

  // Redirect to normal login if not in Electron (after brief check)
  useEffect(() => {
    if (typeof window === "undefined") return;

    const timeout = setTimeout(() => {
      if (!isElectron) {
        router.replace(LOGIN_PATH);
      }
    }, 1000);

    return () => clearTimeout(timeout);
  }, [isElectron, router]);

  // A persisted session (either auth mode) skips the login screen. The splash
  // stays up until something signals ready: on success that is /c's
  // ElectronRouteGuard, on failure here. A requested server form never skips.
  useEffect(() => {
    if (!isElectron) return;
    if (serverFormReason !== null) {
      signalReady();
      return;
    }
    let cancelled = false;
    authApi
      .fetchUserInfo()
      .then(() => {
        if (!cancelled) setStatus("signed-in");
      })
      .catch(() => {
        if (cancelled) return;
        signalReady();
        if (isSelfHosted) setStatus("signed-out");
      });
    return () => {
      cancelled = true;
    };
  }, [isElectron, isSelfHosted, serverFormReason, signalReady]);

  // Listen for the main process signalling it's about to navigate to /c
  useEffect(() => {
    const api = getElectronAPI();
    // Desktop builds older than the auth-redirect event do not expose it.
    if (typeof api?.onAuthRedirecting !== "function") return;
    return api.onAuthRedirecting(() => {
      setStatus("signed-in");
    });
  }, []);

  // Resolved during render, not an effect, so this screen never paints before
  // navigating to the app.
  if (status === "signed-in") {
    redirect(AFTER_SIGN_IN, RedirectType.replace);
  }
  if (status === "signed-out") {
    redirect(LOGIN_PATH, RedirectType.replace);
  }

  const host = useMemo<ServerHost>(
    () => ({
      current: origin
        ? {
            origin,
            isUnreachable: serverFormReason === "unreachable",
            useCloud: () => getElectronAPI()?.switchToGaiaCloud(),
          }
        : null,
      connect: async (address) =>
        (await getElectronAPI()?.connectSelfHostServer(address)) ?? {
          ok: false,
          error: NOT_IN_APP,
        },
    }),
    [origin, serverFormReason],
  );
  const server = useMemo(
    () =>
      asksForServer
        ? // Without the form's reason, the app shows its own sign-in again.
          { host, onBack: () => router.replace(DESKTOP_LOGIN_PATH) }
        : undefined,
    [asksForServer, host, router],
  );
  const ways = useMemo<Ways>(
    () => ({
      google: {
        act: () => {
          track("navigation:cta_clicked", {
            location: "desktop_login_page",
            destination: "workos_oauth",
          });
          openExternal(
            `${apiBaseUrl}/oauth/login/workos/desktop?provider=google`,
          );
        },
      },
      terms: { href: "/terms" },
      privacy: { href: "/privacy" },
      aside: { label: "Use my own server", server: host },
    }),
    [host, openExternal],
  );

  if (isSelfHosted) {
    return (
      <StillCard>
        <section>
          <h1>One moment</h1>
          <p role="status">Opening your server.</p>
        </section>
      </StillCard>
    );
  }
  if (asksForServer && origin === undefined) return <StillCard />;
  return (
    <GaiaCard
      key={serverFormReason}
      ways={ways}
      line={hasFailed ? SIGN_IN_FAILED : undefined}
      server={server}
      next={AFTER_SIGN_IN}
    />
  );
}
