import "../styles/app.css";
import type { ReactNode } from "react";

import { defaultFont, getAllFontVariables } from "@/app/fonts";

/**
 * Bare shell for the secret-request link page. It loads none of the locale
 * layout's third-party scripts, since the page takes a secret into its form.
 */
export default function SecretLinkLayout({
  children,
}: Readonly<{ children: ReactNode }>) {
  return (
    <html lang="en" className={`${getAllFontVariables()} dark`}>
      <body className={`dark ${defaultFont.className}`}>{children}</body>
    </html>
  );
}
