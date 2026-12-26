"use client";

import { Spinner } from "@heroui/react";
import { Link01Icon } from "@icons";
import Image from "next/image";
import { RedirectType, redirect } from "next/navigation";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { useIsSignedOut } from "@/features/auth/hooks/useCurrentUser";
import { useLinkPlatform } from "@/features/auth/hooks/useLinkPlatform";
import { loginHref } from "@/features/auth/utils/loginHref";
import { MascotSpinner } from "@/features/mascot/components/MascotSpinner";

import { LinkCard } from "./LinkCard";
import { InvalidLinkCard, LinkedSuccessCard } from "./LinkPlatformStates";

interface LinkPlatformClientProps {
  platform: string | null;
  token: string | null;
}

export default function LinkPlatformClient({
  platform,
  token,
}: Readonly<LinkPlatformClientProps>) {
  const {
    isAuthenticated,
    hasHydrated,
    config,
    accountInfo,
    error,
    isLinking,
    isLinked,
    handleLink,
  } = useLinkPlatform(platform, token);
  const isSignedOut = useIsSignedOut();

  if (!token || !platform || !config) {
    return <InvalidLinkCard />;
  }

  if (!hasHydrated) {
    return null;
  }

  // Signed out per /me itself, not merely an unloaded user — sign in and come back.
  // Resolved during render, not an effect, so this page never paints before
  // navigating; `redirect` does the same as router.replace.
  if (isSignedOut) {
    const returnUrl = `/auth/link-platform?platform=${encodeURIComponent(platform)}&token=${encodeURIComponent(token)}`;
    redirect(loginHref(returnUrl), RedirectType.replace);
  }

  if (!isAuthenticated) {
    return (
      <div className="flex justify-center py-16">
        <MascotSpinner />
      </div>
    );
  }

  if (isLinked) {
    return <LinkedSuccessCard platformName={config.name} />;
  }

  return (
    <LinkCard>
      <Image
        src={config.iconSrc}
        alt={`${config.name} icon`}
        width={64}
        height={64}
        className="mx-auto mb-5 h-16 w-16"
      />
      <h2 className="mb-2 text-xl font-semibold text-ink-strong">
        Connect {config.name} to GAIA
      </h2>
      {(accountInfo?.displayName || accountInfo?.username) && (
        <p className="mb-1 text-sm font-medium text-ink-body">
          {accountInfo.displayName ?? accountInfo.username}
          {accountInfo.username && accountInfo.displayName ? (
            <span className="ml-1 text-ink-faint">@{accountInfo.username}</span>
          ) : null}
        </p>
      )}
      <p className="mb-6 text-sm text-ink-muted">
        Chat with GAIA, your personal AI assistant, right inside {config.name}.
        Fully synced with your account.
      </p>

      {error && <p className="mb-4 text-sm text-danger">{error}</p>}

      <GaiaButton
        size="lg"
        fullWidth
        className="font-medium"
        onPress={handleLink}
        isDisabled={isLinking}
      >
        {isLinking ? (
          <Spinner size="sm" color="current" />
        ) : (
          <Link01Icon className="h-5 w-5" />
        )}
        Connect {config.name}
      </GaiaButton>
    </LinkCard>
  );
}
