import "../styles/app.css";
import type { ReactNode } from "react";

import { defaultFont, getAllFontVariables } from "@/app/fonts";
import { THEME_BOOT_SCRIPT } from "@/lib/theme/bootScript";

/**
 * Bare shell for the phone sign-in landing page scanned from the QR in chat.
 * Like /connect, it loads none of the locale layout's third-party analytics
 * scripts, since the page URL carries a live single-use sign-in code.
 */
export default function ConnectPhoneLayout({
  children,
}: Readonly<{ children: ReactNode }>) {
  return (
    <html
      lang="en"
      className={`${getAllFontVariables()} dark`}
      suppressHydrationWarning
    >
      <head>
        <script>{THEME_BOOT_SCRIPT}</script>
      </head>
      <body className={defaultFont.className}>{children}</body>
    </html>
  );
}
