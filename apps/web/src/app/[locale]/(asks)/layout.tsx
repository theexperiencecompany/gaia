import "../../styles/app.css";
import type { Metadata } from "next";
import type { ReactNode } from "react";

import { Toaster } from "@/components/ui/Toaster";
import SiteProviders from "@/layouts/SiteProviders";

const PREVIEW_TITLE = "GAIA needs your answer";
const PREVIEW_DESCRIPTION =
  "See where each thing came from, change the words if you like, and answer.";

/**
 * What a message from GAIA opens on a phone. The token after the link's # is the authority, so
 * there is no sign-in and no app around it, and no address it is on may leak or be indexed.
 */
export const metadata: Metadata = {
  title: "Needs you",
  robots: { index: false, follow: false },
  referrer: "no-referrer",
  // How the link looks in a chat. With no image, iMessage keeps it to one small line and our icon.
  openGraph: {
    title: PREVIEW_TITLE,
    description: PREVIEW_DESCRIPTION,
    siteName: "GAIA",
    images: [],
  },
  twitter: {
    card: "summary",
    title: PREVIEW_TITLE,
    description: PREVIEW_DESCRIPTION,
    images: [],
  },
};

export default function AsksLayout({
  children,
}: Readonly<{ children: ReactNode }>) {
  return (
    <SiteProviders>
      <div className="bg-page">{children}</div>
      <Toaster position="top-center" />
    </SiteProviders>
  );
}
