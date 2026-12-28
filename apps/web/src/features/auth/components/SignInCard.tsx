"use client";

import type { Ways } from "@shared/sign-in/way-in";
import { RedirectType, redirect } from "next/navigation";
import { useEffect, useMemo } from "react";
import { useElectron } from "@/hooks/useElectron";
import { apiBaseUrl } from "@/lib/api/baseUrl";
import { DESKTOP_LOGIN_PATH, SIGN_IN_FAILED } from "../constants";
import { hasSessionHint } from "../utils/sessionHint";
import { GaiaCard } from "./GaiaCard";

const AFTER_SIGN_IN = "/c";

/** WorkOS's own login page, or Google's, coming back to where the visitor was going. */
function browserLogin(returnUrl: string | undefined, provider?: "google") {
  const query = new URLSearchParams();
  if (provider) query.set("provider", provider);
  if (returnUrl) query.set("return_url", returnUrl);
  return `${apiBaseUrl}/oauth/login/workos?${query}`;
}

interface SignInCardProps {
  /** Where they were going, already checked to be a page of ours. */
  returnUrl?: string;
  /** They are back from a sign-in elsewhere that did not work. */
  hasFailed: boolean;
}

/** Signing in to GAIA Cloud in a browser. */
export function SignInCard({
  returnUrl,
  hasFailed,
}: Readonly<SignInCardProps>) {
  const { isElectron } = useElectron();
  const next = returnUrl ?? AFTER_SIGN_IN;

  // The site's "Get started" buttons lead here for everyone: somebody signed in goes on instead.
  useEffect(() => {
    if (isElectron || hasFailed || !hasSessionHint()) return;
    void import("../api/signInHost")
      .then(({ isSignedIn }) => isSignedIn())
      .then((signedIn) => {
        if (signedIn) window.location.replace(next);
      });
  }, [isElectron, hasFailed, next]);

  const ways = useMemo<Ways>(
    () => ({
      google: { href: browserLogin(returnUrl, "google") },
      terms: { href: "/terms" },
      privacy: { href: "/privacy" },
      aside: { label: "Trouble signing in?", href: browserLogin(returnUrl) },
    }),
    [returnUrl],
  );

  // Google never finishes inside the desktop app's window; its own page sends them to a browser.
  if (isElectron)
    redirect(
      DESKTOP_LOGIN_PATH + (hasFailed ? "?error=1" : ""),
      RedirectType.replace,
    );

  return (
    <GaiaCard
      ways={ways}
      line={hasFailed ? SIGN_IN_FAILED : undefined}
      next={next}
    />
  );
}
