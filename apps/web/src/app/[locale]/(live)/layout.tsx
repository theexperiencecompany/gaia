import "../../styles/app.css";
import type { Metadata } from "next";
import type { ReactNode } from "react";
import { Toaster } from "@/components/ui/Toaster";
import LazyMotionProvider from "@/features/landing/components/LazyMotionProvider";
import RootProviders from "@/layouts/RootProviders";

/**
 * The browser pages a chat app's link (or the web card's "open") lands on: the
 * full-page live browser and a finished run's recap. The link's code or token
 * is the authority, so no web session or app chrome;
 * a capability URL must never be indexed. Toaster: the decision's failure
 * toast, since this group sits outside (main)/(landing), which own theirs;
 * LazyMotion for the live screen's control overlay, likewise.
 */
export const dynamic = "force-dynamic";

export const metadata: Metadata = {
  title: "Live browser",
  robots: { index: false, follow: false },
  referrer: "no-referrer",
};

export default function LiveLayout({
  children,
}: Readonly<{ children: ReactNode }>) {
  return (
    <RootProviders>
      <LazyMotionProvider>{children}</LazyMotionProvider>
      <Toaster position="top-center" />
    </RootProviders>
  );
}
