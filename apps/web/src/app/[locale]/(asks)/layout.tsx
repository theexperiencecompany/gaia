import "../../styles/app.css";
import type { Metadata } from "next";
import type { ReactNode } from "react";

import { Toaster } from "@/components/ui/Toaster";
import SiteProviders from "@/layouts/SiteProviders";

/**
 * What a message from GAIA opens on a phone. The token after the link's # is the authority, so
 * there is no sign-in and no app around it, and no address it is on may leak or be indexed.
 */
export const metadata: Metadata = {
  title: "Needs you",
  robots: { index: false, follow: false },
  referrer: "no-referrer",
};

export default function AsksLayout({
  children,
}: Readonly<{ children: ReactNode }>) {
  return (
    <SiteProviders>
      {children}
      <Toaster position="top-center" />
    </SiteProviders>
  );
}
