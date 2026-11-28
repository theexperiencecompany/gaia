import { ConnectIcon } from "@icons";
import type { Metadata } from "next";
import { cookies } from "next/headers";

import { EffectConnectBranch } from "@/components/effect/EffectAuthBranch";
import { RaisedButton } from "@/components/ui/raised-button";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import {
  CONNECT_LINK_COOKIE,
  CONNECT_LINK_ERROR_MESSAGES,
} from "@/features/integrations/constants/connect";
import { generatePageMetadata } from "@/lib/seo";

export const metadata: Metadata = generatePageMetadata({
  title: "Connect an integration",
  description:
    "Continue to connect an integration to your GAIA account from a link GAIA sent you.",
  path: "/connect",
  noIndex: true,
});

/** The `?effect=1` preview's API origin, the same base the other ports use. */
const PREVIEW_API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

/**
 * The Continue step for a bot connect link. The code arrives in a cookie set by
 * /connect/<code>, and is spent only when the user presses Continue.
 */
export default async function ConnectLinkPage({
  searchParams,
}: {
  searchParams?: Promise<{ effect?: string }>;
} = {}) {
  const apiBaseUrl = process.env.NEXT_PUBLIC_API_BASE_URL;
  if (!apiBaseUrl) {
    throw new Error("NEXT_PUBLIC_API_BASE_URL is not set");
  }
  const effect = (await searchParams)?.effect;
  const code = (await cookies()).get(CONNECT_LINK_COOKIE)?.value;
  const action = `${apiBaseUrl.replace(/\/+$/, "")}/integrations/connect-link`;

  if (effect === "1" && EFFECT_UI_ENABLED) {
    return (
      <EffectConnectBranch
        apiBaseUrl={PREVIEW_API_BASE_URL}
        action={action}
        code={code ?? ""}
        invalidLinkMessage={CONNECT_LINK_ERROR_MESSAGES.invalid_or_expired_link}
      />
    );
  }

  return (
    <div className="flex min-h-screen items-center justify-center bg-black p-4">
      <div className="w-full max-w-md rounded-3xl bg-zinc-900 p-8 text-center">
        <ConnectIcon className="mx-auto mb-5 h-12 w-12 text-primary" />
        <h1 className="mb-2 text-xl font-semibold text-white">
          Connect your integration
        </h1>
        {code ? (
          <form method="post" action={action}>
            <input type="hidden" name="code" value={code} />
            <p className="mb-6 text-sm text-zinc-400">
              GAIA sent you this link to connect an account. It works once and
              expires an hour after it was sent.
            </p>
            <RaisedButton
              type="submit"
              size="lg"
              color="#00bbff"
              className="w-full font-medium"
            >
              Continue
            </RaisedButton>
          </form>
        ) : (
          <p className="text-sm text-zinc-400">
            {CONNECT_LINK_ERROR_MESSAGES.invalid_or_expired_link}
          </p>
        )}
      </div>
    </div>
  );
}
