"use client";

import { Spinner } from "@heroui/react";
import Link from "next/link";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { LinkButton } from "@/components/shared/LinkButton";
import { AuthShell } from "@/features/auth/components/AuthShell";
import { workosLoginUrl } from "@/features/auth/utils/signupCta";
import { GUEST_WELCOME_PATH } from "../constants";
import {
  type GuestClaimPhase,
  useGuestCheckoutClaim,
} from "../hooks/useGuestCheckoutClaim";

const SUPPORT_EMAIL = "support@heygaia.io";

const COPY: Record<GuestClaimPhase, { title: string; subtitle: string }> = {
  loading: { title: "One moment", subtitle: "Checking your payment." },
  nothingToClaim: { title: "One moment", subtitle: "Taking you to GAIA." },
  needsAccount: {
    title: "Payment received",
    subtitle: "Create your account and your day with GAIA starts.",
  },
  claiming: {
    title: "Setting up your account",
    subtitle: "Adding GAIA Pro to it now.",
  },
  notPaid: {
    title: "The payment didn't go through",
    subtitle: "You haven't been charged. You can try again.",
  },
  failed: {
    title: "We couldn't add Pro to your account yet",
    subtitle: `Your payment is safe. Try again, or write to ${SUPPORT_EMAIL} and we'll sort it out.`,
  },
};

/** Where a visitor who paid before signing up creates the account their payment belongs to. */
export function GuestWelcome() {
  const { phase, retry, skip } = useGuestCheckoutClaim();
  const { title, subtitle } = COPY[phase];

  return (
    <AuthShell title={title} subtitle={subtitle}>
      {(phase === "loading" || phase === "claiming") && (
        <div className="flex justify-center">
          <Spinner aria-label={title} />
        </div>
      )}
      {phase === "needsAccount" && (
        <>
          <LinkButton
            href={workosLoginUrl({
              signUp: true,
              returnTo: GUEST_WELCOME_PATH,
            })}
            variant="primary"
            shape="pill"
            fullWidth
          >
            Create your account
          </LinkButton>
          <p className="mt-4 text-center text-sm text-zinc-400">
            Already have an account?{" "}
            <Link
              href={workosLoginUrl({
                signUp: false,
                returnTo: GUEST_WELCOME_PATH,
              })}
              className="text-primary"
            >
              Sign in
            </Link>
          </p>
        </>
      )}
      {phase === "notPaid" && (
        <LinkButton href="/demo" variant="primary" shape="pill" fullWidth>
          Back to your demo
        </LinkButton>
      )}
      {phase === "failed" && (
        <div className="flex flex-col gap-2">
          <GaiaButton variant="primary" shape="pill" fullWidth onPress={retry}>
            Try again
          </GaiaButton>
          <GaiaButton variant="ghost" shape="pill" fullWidth onPress={skip}>
            Continue without it
          </GaiaButton>
        </div>
      )}
    </AuthShell>
  );
}
