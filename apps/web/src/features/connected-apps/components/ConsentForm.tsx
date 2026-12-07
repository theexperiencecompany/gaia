"use client";

import { Spinner } from "@heroui/react";
import { AlertCircleIcon } from "@icons";
import { RedirectType, redirect, useSearchParams } from "next/navigation";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { loginHref } from "@/features/auth/utils/loginHref";
import { CONSENT_PATH, CONSENT_REQUEST_PARAM } from "../constants";
import { useConsentRequest } from "../hooks/useConsentRequest";
import { ConsentCard } from "./ConsentCard";

export function ConsentForm() {
  const requestId = useSearchParams().get(CONSENT_REQUEST_PARAM);
  const consent = useConsentRequest(requestId);

  if (!consent.hasHydrated) return null;

  if (!consent.isAuthenticated && requestId) {
    const returnUrl = `${CONSENT_PATH}?${CONSENT_REQUEST_PARAM}=${encodeURIComponent(requestId)}`;
    redirect(loginHref(returnUrl), RedirectType.replace);
  }

  if (consent.isExpired) {
    return (
      <div className="flex flex-col items-center gap-3 rounded-2xl bg-zinc-800 p-8 text-center">
        <AlertCircleIcon className="size-8 text-zinc-400" />
        <h2 className="text-lg font-medium">This request has expired</h2>
        <p className="text-pretty text-sm text-zinc-400">
          Go back to the app and connect to GAIA again.
        </p>
      </div>
    );
  }

  if (consent.loadFailed) {
    return (
      <div className="flex flex-col items-center gap-3 rounded-2xl bg-zinc-800 p-8 text-center text-sm text-zinc-400">
        <span>Couldn&apos;t load this request.</span>
        <GaiaButton
          size="sm"
          variant="default-soft"
          onPress={() => void consent.retry()}
        >
          Retry
        </GaiaButton>
      </div>
    );
  }

  if (consent.isLoading || !consent.prompt) {
    return (
      <div className="flex justify-center py-16">
        <Spinner />
      </div>
    );
  }

  return (
    <ConsentCard
      prompt={consent.prompt}
      canOfferWrite={consent.canOfferWrite}
      allowWrite={consent.allowWrite}
      onAllowWriteChange={consent.setAllowWrite}
      onDecide={consent.decide}
      pendingDecision={consent.pendingDecision}
    />
  );
}
