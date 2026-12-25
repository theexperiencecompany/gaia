import type { Metadata } from "next";

import { DESKTOP_LOGIN_PATH } from "@/features/auth/constants";
import { generatePageMetadata } from "@/lib/seo";

export const metadata: Metadata = generatePageMetadata({
  title: "Desktop Login",
  description:
    "Sign in to the GAIA desktop app. Authenticate in your browser and return to the app automatically.",
  path: DESKTOP_LOGIN_PATH,
  noIndex: true,
});

export default function DesktopLoginLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return <>{children}</>;
}
