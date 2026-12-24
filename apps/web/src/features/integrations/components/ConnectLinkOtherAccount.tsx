import type { ConnectLinkPreviewResponse } from "@shared/api/generated";
import { QueryClientProvider } from "@tanstack/react-query";
import { useRouter } from "next/navigation";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { RaisedButton } from "@/components/ui/raised-button";
import { useLogout } from "@/features/auth/hooks/useLogout";
import { getQueryClient } from "@/lib/queryClient";

import { CONNECT_LINK_PATH } from "../constants/connect";
import { ConnectLinkLogos } from "./ConnectLinkLogos";

/** Sign out here, sign in to the other account, and come back to the link, which is still unspent. */
function SwitchAccountButton() {
  const { logout } = useLogout();
  return (
    <GaiaButton
      variant="default-soft"
      size="lg"
      fullWidth
      shape="sm"
      className="h-11 text-sm"
      onPress={() => logout(CONNECT_LINK_PATH)}
    >
      Switch account
    </GaiaButton>
  );
}

/**
 * A link made by one GAIA account, opened while signed in to another. It cannot be
 * finished from here, and may be someone else's, so stopping is the main button.
 */
export function ConnectLinkOtherAccount({
  preview,
  signedInAs,
}: Readonly<{
  preview: ConnectLinkPreviewResponse;
  signedInAs: string;
}>) {
  const router = useRouter();
  const account = preview.account_email;
  return (
    <>
      <ConnectLinkLogos preview={preview} />
      <h1 className="mb-2 text-balance text-xl font-semibold text-ink-strong">
        This link is for another GAIA account
      </h1>
      <p className="mb-4 text-pretty wrap-break-word text-sm text-ink-body">
        It connects {preview.integration_name} to{" "}
        {account ? (
          <span className="font-medium text-ink-strong">{account}</span>
        ) : (
          "a different account"
        )}
        .
        <br />
        You&apos;re signed in as{" "}
        <span className="font-medium text-ink-strong">{signedInAs}</span>.
      </p>
      <p className="mb-6 text-balance wrap-break-word text-sm text-ink-muted">
        {account
          ? `If you don't know ${account}, don't connect.`
          : "If you didn't ask for this link, don't connect."}
      </p>
      <div className="flex flex-col gap-2">
        {/* routed, not linked: RaisedButton is a <button>, invalid inside <a> */}
        <RaisedButton
          type="button"
          size="lg"
          tone="accent"
          className="w-full font-medium"
          onClick={() => router.push("/")}
        >
          Don&apos;t connect
        </RaisedButton>
        <QueryClientProvider client={getQueryClient()}>
          <SwitchAccountButton />
        </QueryClientProvider>
      </div>
    </>
  );
}
