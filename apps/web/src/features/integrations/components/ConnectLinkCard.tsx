"use client";

import { Skeleton } from "@heroui/react";

import { GaiaButton } from "@/components/shared/GaiaButton";

import { useConnectLinkPreview } from "../hooks/useConnectLinkPreview";
import { ConnectLinkExpired } from "./ConnectLinkExpired";
import { ConnectLinkLogos } from "./ConnectLinkLogos";
import { ConnectLinkOtherAccount } from "./ConnectLinkOtherAccount";

interface ConnectLinkCardProps {
  code: string;
  action: string;
}

/**
 * The Continue form for a bot connect link, headed by what it connects and for
 * which account. Only Continue spends the code; the preview never does.
 */
export function ConnectLinkCard({
  code,
  action,
}: Readonly<ConnectLinkCardProps>) {
  const { state, retry } = useConnectLinkPreview(code);

  if (state.kind === "expired") {
    return <ConnectLinkExpired />;
  }
  if (state.kind === "loading") {
    return <Skeleton className="mx-auto h-64 w-full rounded-2xl" />;
  }
  if (state.kind === "unavailable") {
    return (
      <>
        <h1 className="mb-2 text-xl font-semibold text-ink-strong">
          Connect your integration
        </h1>
        <p className="mb-6 text-sm text-ink-muted">
          This link couldn&apos;t be loaded. It still works, so try again in a
          moment.
        </p>
        <GaiaButton size="lg" fullWidth className="font-medium" onPress={retry}>
          Try again
        </GaiaButton>
      </>
    );
  }

  const { preview } = state;
  if (!preview.confirm_token) {
    return <ConnectLinkOtherAccount preview={preview} />;
  }
  return (
    <form method="post" action={action}>
      <input type="hidden" name="code" value={code} />
      <input type="hidden" name="confirm_token" value={preview.confirm_token} />
      <ConnectLinkLogos preview={preview} />
      <h1 className="mb-2 text-xl font-semibold text-ink-strong">
        Connect {preview.integration_name} to GAIA
      </h1>
      {preview.account_email && (
        <p className="mb-4 text-sm text-ink-body">
          For your GAIA account{" "}
          <span className="font-medium text-ink-strong">
            {preview.account_email}
          </span>
        </p>
      )}
      <p className="mb-6 text-sm text-ink-faint">
        This link works once and expires an hour after it was sent.
      </p>
      <GaiaButton type="submit" size="lg" fullWidth className="font-medium">
        Continue to {preview.integration_name}
      </GaiaButton>
    </form>
  );
}
