import type { Metadata } from "next";

import { LinkPageCard } from "@/components/shared/LinkPageCard";
import { SecretLinkPage } from "@/features/vault/components/SecretLinkPage";
import { generatePageMetadata } from "@/lib/seo";

export const metadata: Metadata = generatePageMetadata({
  title: "Add a secret",
  description: "Enter a secret GAIA asked for, on a page only you can open.",
  path: "/secret",
  noIndex: true,
});

interface SecretLinkRouteProps {
  params: Promise<{ code: string }>;
}

/** A short link GAIA sent in a chat app: the secret goes in here, signed in, never in the chat. */
export default async function SecretLinkRoute({
  params,
}: SecretLinkRouteProps) {
  const { code } = await params;
  return (
    <LinkPageCard>
      <SecretLinkPage
        code={code}
        returnPath={`/secret/${encodeURIComponent(code)}`}
      />
    </LinkPageCard>
  );
}
