import { Spinner } from "@heroui/react";

import { ConsentDetails } from "@/components/shared/ConsentDetails";
import { LoadError } from "@/components/shared/LoadError";
import type { useLinkPlatform } from "@/features/auth/hooks/useLinkPlatform";

type LinkFlow = ReturnType<typeof useLinkPlatform>;

interface LinkConsentProps {
  platformName: string;
  chatAccount: LinkFlow["chatAccount"];
  gaiaEmail: LinkFlow["gaiaEmail"];
}

/** The username leads: it names one account, while a display name can be anyone's. */
function chatAccountName({
  username,
  display_name: displayName,
}: NonNullable<LinkFlow["chatAccount"]["data"]>): string {
  if (!username) return displayName || "Name not given";
  return displayName ? `@${username} (${displayName})` : `@${username}`;
}

/** Both accounts this link would join, or why the chat one is unknown. */
export function LinkConsent({
  platformName,
  chatAccount: { data, isError, refetch },
  gaiaEmail,
}: Readonly<LinkConsentProps>) {
  if (isError) {
    return (
      <LoadError
        layout="inline"
        className="justify-center"
        title={`Could not load this ${platformName} account`}
        onRetry={() => void refetch()}
      />
    );
  }
  if (!data || !gaiaEmail) return <Spinner size="sm" />;
  return (
    <ConsentDetails
      details={[
        { label: `${platformName} account`, value: chatAccountName(data) },
        { label: "GAIA account", value: gaiaEmail },
      ]}
      warning={`Only connect a ${platformName} account that is yours. If someone sent you this link, don't connect it: they could use your GAIA from their ${platformName}.`}
    />
  );
}
