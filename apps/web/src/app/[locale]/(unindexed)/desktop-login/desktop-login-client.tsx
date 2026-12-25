"use client";

import { Spinner } from "@heroui/react";
import type { DesktopServerFormReason } from "@shared/desktop-tools";
import Image from "next/image";
import Link from "next/link";
import { RedirectType, redirect, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { RaisedButton } from "@/components/ui/raised-button";
import { authApi } from "@/features/auth/api/authApi";
import { useElectron } from "@/hooks/useElectron";
import { track } from "@/lib/analytics";
import { getElectronAPI } from "@/lib/electron/api";
import { DesktopLoginCard } from "./desktop-login-card";
import { SelfHostServerForm } from "./self-host-server-form";

interface DesktopLoginClientProps {
  /** True when a self-hosted server (AUTH_MODE=local) serves this page: the
   * desktop app loaded the server itself, which signs in at its own /login. */
  isSelfHosted: boolean;
  /** Why the desktop app opened this page on its server form (tray or a
   * failed server load), or null for a normal launch. */
  serverFormReason: DesktopServerFormReason | null;
}

const LINE = "Work, life, all of it. I’ll get it done.";

/**
 * The desktop app's login on the web. The app signs people in itself since 0.11;
 * this page is for older installs, for the server form, and for when the app's own
 * page fails. It opens the system browser and waits for the deep link back.
 */
export function DesktopLoginClient({
  isSelfHosted,
  serverFormReason,
}: Readonly<DesktopLoginClientProps>) {
  const { isElectron, openExternal, signalReady } = useElectron();
  const router = useRouter();
  const [status, setStatus] = useState<
    "ready" | "waiting" | "redirecting" | "signed-out"
  >("ready");
  const [showServerForm, setShowServerForm] = useState(
    serverFormReason !== null,
  );
  const [selfHostOrigin, setSelfHostOrigin] = useState<string | null>(null);

  useEffect(() => {
    if (isSelfHosted) return;
    let cancelled = false;
    getElectronAPI()
      ?.getDesktopSettings()
      .then(({ settings }) => {
        if (!cancelled) setSelfHostOrigin(settings.selfHostOrigin);
      })
      .catch((error: unknown) => {
        console.error("Failed to read the desktop settings:", error);
      });
    return () => {
      cancelled = true;
    };
  }, [isSelfHosted]);

  // Redirect to normal login if not in Electron (after brief check)
  useEffect(() => {
    if (typeof window === "undefined") return;

    const timeout = setTimeout(() => {
      if (!isElectron) {
        router.replace("/login");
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
        if (!cancelled) setStatus("redirecting");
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
      setStatus("redirecting");
    });
  }, []);

  // Resolved during render, not an effect, so this screen never paints before
  // navigating to the app.
  if (status === "redirecting") {
    redirect("/c", RedirectType.replace);
  }
  if (status === "signed-out") {
    redirect("/login", RedirectType.replace);
  }

  const openLogin = (provider?: "google") => {
    const apiBaseUrl =
      process.env.NEXT_PUBLIC_API_BASE_URL || "https://api.heygaia.io/api/v1/";
    const query = provider ? `?provider=${provider}` : "";

    track("navigation:cta_clicked", {
      location: "desktop_login_page",
      destination: "workos_oauth",
    });
    openExternal(`${apiBaseUrl}oauth/login/workos/desktop${query}`);
    setStatus("waiting");
  };

  if (isSelfHosted) {
    return (
      <DesktopLoginCard title="One moment" line="Opening your server.">
        <Spinner color="current" />
      </DesktopLoginCard>
    );
  }

  if (selfHostOrigin || showServerForm) {
    return (
      <DesktopLoginCard
        title="Your own server"
        line="I’ll run on the GAIA you host."
        footer={
          !selfHostOrigin && (
            <GaiaButton
              variant="text"
              size="sm"
              tone="muted"
              onPress={() => {
                setShowServerForm(false);
                // Without the form's reason, the app shows its own sign-in again.
                router.replace("/desktop-login");
              }}
            >
              Go back
            </GaiaButton>
          )
        }
      >
        <SelfHostServerForm
          currentOrigin={selfHostOrigin}
          unreachable={serverFormReason === "unreachable"}
        />
      </DesktopLoginCard>
    );
  }

  if (status === "waiting") {
    return (
      <DesktopLoginCard
        title="Finish in your browser"
        line="I’ll be here when you’re done."
      >
        <Spinner color="current" />
        <GaiaButton
          variant="text"
          size="sm"
          className="mt-4"
          onPress={() => setStatus("ready")}
        >
          Go back
        </GaiaButton>
      </DesktopLoginCard>
    );
  }

  return (
    <DesktopLoginCard
      title="Hand me anything"
      line={LINE}
      footer={
        <GaiaButton
          variant="text"
          size="sm"
          tone="muted"
          onPress={() => setShowServerForm(true)}
        >
          Use my own server
        </GaiaButton>
      }
    >
      <RaisedButton
        tone="contrast"
        shape="pill"
        size="lg"
        className="w-full"
        onClick={() => openLogin("google")}
      >
        <Image src="/images/icons/google.webp" alt="" width={18} height={18} />
        Continue with Google
      </RaisedButton>
      <GaiaButton
        variant="glass"
        shape="pill"
        size="lg"
        fullWidth
        onPress={() => openLogin()}
      >
        Continue with email
      </GaiaButton>
      <p className="mt-1 text-xs text-on-dark">
        By continuing you agree to the{" "}
        <Link href="/terms" className="underline">
          Terms
        </Link>{" "}
        and{" "}
        <Link href="/privacy" className="underline">
          Privacy Policy
        </Link>
      </p>
    </DesktopLoginCard>
  );
}
