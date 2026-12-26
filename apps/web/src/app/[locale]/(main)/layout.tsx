import "../../styles/app.css";
import type { Metadata } from "next";
import type { ReactNode } from "react";
import { MainLayoutShell } from "@/components/layouts/MainLayoutShell";
import RootProviders from "@/layouts/RootProviders";

/** Signed-in app routes are per-user, so none belongs in a search index, on top of robots.txt keeping crawlers out. */
export const metadata: Metadata = {
  robots: { index: false, follow: false },
};

/** The signed-in app renders no per-user data on the server, so its pages prerender and a click never waits for one. */
export default function MainLayout({
  children,
}: Readonly<{ children: ReactNode }>) {
  return (
    <RootProviders>
      <MainLayoutShell>{children}</MainLayoutShell>
    </RootProviders>
  );
}
