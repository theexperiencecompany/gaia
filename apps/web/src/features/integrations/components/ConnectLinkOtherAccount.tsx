import type { ConnectLinkPreviewResponse } from "@shared/api/generated";
import { QueryClientProvider } from "@tanstack/react-query";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { LinkButton } from "@/components/shared/LinkButton";
import { useLogout } from "@/features/auth/hooks/useLogout";
import { getQueryClient } from "@/lib/queryClient";

import { CONNECT_LINK_PATH } from "../constants/connect";

/** Sign out here, sign in to the other account, and come back to the link, which is still unspent. */
function SwitchAccountButton() {
  const { logout } = useLogout();
  return (
    <GaiaButton
      variant="default-soft"
      size="lg"
      fullWidth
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
}: {
  preview: ConnectLinkPreviewResponse;
  signedInAs: string;
}) {
  return (
    <>
      <h1 className="mb-3 text-xl font-semibold text-white">
        This link is for another GAIA account
      </h1>
      <p className="mb-3 text-sm text-zinc-300">
        It was made by{" "}
        <span className="font-medium text-white">{preview.account_email}</span>.
        You&apos;re signed in as{" "}
        <span className="font-medium text-white">{signedInAs}</span>. To connect
        your {preview.integration_name} to that account, switch to it first.
      </p>
      <p className="mb-6 text-sm text-zinc-300">
        Don&apos;t recognise that address? Stop here. Nothing has been
        connected.
      </p>
      <div className="flex flex-col gap-2">
        <LinkButton href="/" variant="primary" size="lg" fullWidth>
          Don&apos;t connect
        </LinkButton>
        <QueryClientProvider client={getQueryClient()}>
          <SwitchAccountButton />
        </QueryClientProvider>
      </div>
    </>
  );
}
