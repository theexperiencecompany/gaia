"use client";

import type { SignupProps } from "@heygaia/effect-ui/pages/auth/SignupPage";
import dynamic from "next/dynamic";

/**
 * The `?effect=1` branches for the public auth surfaces. Each chunk loads only
 * when its branch renders; the landing shell, its nav and its footer stay
 * React.
 */

const EffectAuthLoginPage = dynamic(
  () =>
    import("./pages/EffectAuthLoginPage").then(
      (module) => module.EffectAuthLoginPage,
    ),
  { ssr: false, loading: () => null },
);

const EffectAuthSignupPage = dynamic(
  () =>
    import("./pages/EffectAuthSignupPage").then(
      (module) => module.EffectAuthSignupPage,
    ),
  { ssr: false, loading: () => null },
);

const EffectAuthRedirectLoader = dynamic(
  () =>
    import("./pages/EffectAuthRedirectLoader").then(
      (module) => module.EffectAuthRedirectLoader,
    ),
  { ssr: false, loading: () => null },
);

const EffectAuthDesktopLoginPage = dynamic(
  () =>
    import("./pages/EffectAuthDesktopLoginPage").then(
      (module) => module.EffectAuthDesktopLoginPage,
    ),
  { ssr: false, loading: () => null },
);

const EffectProfilePage = dynamic(
  () =>
    import("./pages/EffectProfilePage").then(
      (module) => module.EffectProfilePage,
    ),
  { ssr: false, loading: () => null },
);

const EffectConnectPage = dynamic(
  () =>
    import("./pages/EffectConnectPage").then(
      (module) => module.EffectConnectPage,
    ),
  { ssr: false, loading: () => null },
);

/** The local-auth login form inside `AuthShell`. */
export function EffectAuthLoginBranch({ apiBaseUrl }: { apiBaseUrl: string }) {
  return <EffectAuthLoginPage apiBaseUrl={apiBaseUrl} />;
}

/** The local-auth signup form, or the invite-only notice, inside `AuthShell`. */
export function EffectAuthSignupBranch({
  apiBaseUrl,
  invite,
  mode,
}: {
  apiBaseUrl: string;
  invite: string | null;
  mode: SignupProps["mode"];
}) {
  return (
    <EffectAuthSignupPage apiBaseUrl={apiBaseUrl} invite={invite} mode={mode} />
  );
}

/**
 * The hosted auth screen: React's `<div className="h-screen">` wrapper around
 * the redirect loader, which paints but does not navigate.
 */
export function EffectAuthRedirectBranch({
  apiBaseUrl,
}: {
  apiBaseUrl: string;
}) {
  return <EffectAuthRedirectLoader apiBaseUrl={apiBaseUrl} />;
}

export function EffectAuthDesktopLoginBranch({
  apiBaseUrl,
  isSelfHosted,
  serverFormReason,
}: {
  apiBaseUrl: string;
  isSelfHosted: boolean;
  serverFormReason: "choose" | "unreachable" | null;
}) {
  return (
    <EffectAuthDesktopLoginPage
      apiBaseUrl={apiBaseUrl}
      isSelfHosted={isSelfHosted}
      serverFormReason={serverFormReason}
    />
  );
}

/** The public profile card, keyed by the route's card id. */
export function EffectProfileBranch({
  apiBaseUrl,
  cardId,
}: {
  apiBaseUrl: string;
  cardId: string;
}) {
  return <EffectProfilePage apiBaseUrl={apiBaseUrl} cardId={cardId} />;
}

/** The connect-link Continue form. */
export function EffectConnectBranch({
  apiBaseUrl,
  action,
  code,
  invalidLinkMessage,
}: {
  apiBaseUrl: string;
  action: string;
  code: string;
  invalidLinkMessage: string;
}) {
  return (
    <EffectConnectPage
      apiBaseUrl={apiBaseUrl}
      action={action}
      code={code}
      invalidLinkMessage={invalidLinkMessage}
    />
  );
}
