"use client";

import type { ApproveDeviceProps } from "@heygaia/effect-ui/pages/app/ApproveDevicePage";
import type { LinkPlatformProps } from "@heygaia/effect-ui/pages/app/LinkPlatformPage";
import dynamic from "next/dynamic";

/**
 * The `?effect=1` branches for the small authenticated utility routes. Each
 * chunk loads only when its branch renders; the app shell, auth guards,
 * redirects and metadata stay React.
 */

const EffectFileIconsPage = dynamic(
  () =>
    import("./pages/EffectFileIconsPage").then(
      (module) => module.EffectFileIconsPage,
    ),
  { ssr: false, loading: () => null },
);

const EffectApproveDevicePage = dynamic(
  () =>
    import("./pages/EffectApproveDevicePage").then(
      (module) => module.EffectApproveDevicePage,
    ),
  { ssr: false, loading: () => null },
);

const EffectLinkPlatformPage = dynamic(
  () =>
    import("./pages/EffectLinkPlatformPage").then(
      (module) => module.EffectLinkPlatformPage,
    ),
  { ssr: false, loading: () => null },
);

export function EffectFileIconsBranch({ apiBaseUrl }: { apiBaseUrl: string }) {
  return <EffectFileIconsPage apiBaseUrl={apiBaseUrl} />;
}

export function EffectApproveDeviceBranch({
  apiBaseUrl,
  prefilledCode,
}: {
  apiBaseUrl: string;
  prefilledCode: ApproveDeviceProps["prefilledCode"];
}) {
  return (
    <EffectApproveDevicePage
      apiBaseUrl={apiBaseUrl}
      prefilledCode={prefilledCode}
    />
  );
}

export function EffectLinkPlatformBranch({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: LinkPlatformProps;
}) {
  return <EffectLinkPlatformPage apiBaseUrl={apiBaseUrl} content={content} />;
}
