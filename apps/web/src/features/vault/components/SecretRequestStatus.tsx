import { Spinner } from "@heroui/react";
import { CheckmarkCircle02Icon } from "@icons";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { loginHref } from "@/features/auth/utils/loginHref";

import type { SecretRequestPhase } from "../hooks/useSecretRequest";

interface SecretRequestStatusProps {
  phase: Exclude<SecretRequestPhase, { kind: "ready" }>;
  /** Where sign-in returns to: the link page itself. */
  returnPath?: string;
}

/** Every state of a secret request but its form: loading, saved, closed, signed out, unreachable. */
export function SecretRequestStatus({
  phase,
  returnPath,
}: SecretRequestStatusProps) {
  switch (phase.kind) {
    case "loading":
      return <Spinner size="sm" />;
    case "saved":
      return (
        <div className="flex items-center gap-2 text-sm text-zinc-300">
          <CheckmarkCircle02Icon className="size-4 shrink-0 text-success" />
          Saved. GAIA picks it up from here.
        </div>
      );
    case "expired":
      return (
        <p className="text-sm text-zinc-400">
          This request is closed: it was already used, or it expired. Ask GAIA
          again if it still needs it.
        </p>
      );
    case "signin":
      return (
        <div className="flex flex-col items-center gap-3">
          <p className="text-sm text-zinc-400">
            Sign in to GAIA with the account this link was sent to.
          </p>
          <GaiaButton
            variant="primary"
            onPress={() => {
              window.location.href = loginHref(returnPath ?? "/");
            }}
          >
            Sign in
          </GaiaButton>
        </div>
      );
    case "unavailable":
      return (
        <p className="text-sm text-zinc-400">
          Couldn&apos;t load this request. Refresh to try again.
        </p>
      );
  }
}
