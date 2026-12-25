import type { ReactNode } from "react";

import LandingLayoutShell from "@/components/layouts/LandingLayoutShell";
import { MAIN_CONTENT_ID } from "@/components/navigation/SkipToContentLink";
import { isSelfhostWeb } from "@/lib/selfhost";

/**
 * GAIA's sign-in card, alone. It is the first page many people load, so it mounts none of the
 * site's providers: nothing here opens a menu, a modal or a toast. A self-hosted server's
 * login is a form built from the site's own components, and keeps them.
 */
export default function SignInLayout({
  children,
}: Readonly<{ children: ReactNode }>) {
  if (isSelfhostWeb())
    return <LandingLayoutShell>{children}</LandingLayoutShell>;
  return <main id={MAIN_CONTENT_ID}>{children}</main>;
}
