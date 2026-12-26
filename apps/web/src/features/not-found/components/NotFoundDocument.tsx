"use client";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState } from "react";
import { defaultFont, getAllFontVariables } from "@/app/fonts";
import { THEME_BOOT_SCRIPT } from "@/lib/theme/bootScript";
import { useThemeSync } from "@/lib/theme/theme";
import { NotFoundPage } from "./NotFoundPage";

/** The whole 404 document: it renders outside the locale layout, so it brings the theme, the fonts and what GAIA needs. */
export function NotFoundDocument() {
  useThemeSync();
  const [queryClient] = useState(() => new QueryClient());
  return (
    <html
      lang="en"
      className={`${getAllFontVariables()} dark`}
      suppressHydrationWarning
    >
      <head>
        <title>Page not found | GAIA</title>
        <script>{THEME_BOOT_SCRIPT}</script>
      </head>
      <body className={defaultFont.className}>
        <QueryClientProvider client={queryClient}>
          <NotFoundPage />
        </QueryClientProvider>
      </body>
    </html>
  );
}
