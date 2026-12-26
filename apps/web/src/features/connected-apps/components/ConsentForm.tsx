"use client";

import { AlertCircleIcon, CheckmarkCircle02Icon } from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import { RedirectType, redirect, useSearchParams } from "next/navigation";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { loginHref } from "@/features/auth/utils/loginHref";
import { MascotSpinner } from "@/features/mascot/components/MascotSpinner";
import { CONSENT_PATH, CONSENT_REQUEST_PARAM } from "../constants";
import { useConsentRequest } from "../hooks/useConsentRequest";
import { ConsentCard } from "./ConsentCard";
import { ConsentNotice } from "./ConsentNotice";

export function ConsentForm() {
  const requestId = useSearchParams().get(CONSENT_REQUEST_PARAM);
  const consent = useConsentRequest(requestId);

  if (!consent.hasHydrated) return null;

  if (consent.isSignedOut && requestId) {
    const returnUrl = `${CONSENT_PATH}?${CONSENT_REQUEST_PARAM}=${encodeURIComponent(requestId)}`;
    redirect(loginHref(returnUrl), RedirectType.replace);
  }

  if (consent.isExpired) {
    return (
      <ConsentNotice
        icon={<AlertCircleIcon className="size-8 text-ink-muted" />}
        title="This request has expired"
        body="Go back to the app and connect to GAIA again."
      />
    );
  }

  if (consent.loadFailed) {
    return (
      <div
        className={surfaceVariants({
          size: "lg",
          className:
            "flex flex-col items-center gap-3 text-center text-sm text-ink-muted",
        })}
      >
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
        <MascotSpinner />
      </div>
    );
  }

  const appName = consent.prompt.app.name;

  if (consent.isUnsafeRedirect) {
    return (
      <ConsentNotice
        icon={<AlertCircleIcon className="size-8 text-warning" />}
        title={`GAIA didn't send you back to ${appName}`}
        body="This app's return address isn't safe to open. Don't connect it."
      />
    );
  }

  if (consent.finishedDecision) {
    return (
      <ConsentNotice
        icon={<CheckmarkCircle02Icon className="size-8 text-success" />}
        title={
          consent.finishedDecision === "approve"
            ? `${appName} is connected`
            : `You declined ${appName}`
        }
        body={`You can go back to ${appName} now.`}
      />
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
