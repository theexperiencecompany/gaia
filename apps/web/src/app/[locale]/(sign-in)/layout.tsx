import type { ReactNode } from "react";

import { MAIN_CONTENT_ID } from "@/components/navigation/SkipToContentLink";

/**
 * GAIA's sign-in card, alone. It is the first page many people load, so it mounts none of the
 * site's providers: nothing here opens a menu, a modal or a toast. A self-hosted server's
 * login is a form built from the site's own components, and keeps them.
 */
export default async function SignInLayout({
  children,
}: Readonly<{ children: ReactNode }>) {
  // Written out, not isSelfhostWeb(): the build then drops the branch, and its code, from GAIA Cloud.
  if (process.env.NEXT_PUBLIC_GAIA_SELFHOST === "true") {
    const { default: LandingLayoutShell } = await import(
      "@/components/layouts/LandingLayoutShell"
    );
    return <LandingLayoutShell>{children}</LandingLayoutShell>;
  }
  return <main id={MAIN_CONTENT_ID}>{children}</main>;
}
