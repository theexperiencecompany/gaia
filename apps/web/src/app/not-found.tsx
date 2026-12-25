"use client";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState } from "react";
import { defaultFont, getAllFontVariables } from "@/app/fonts";
import { NotFoundPage } from "@/features/not-found/components/NotFoundPage";
import { THEME_BOOT_SCRIPT } from "@/lib/theme/bootScript";
import { useThemeSync } from "@/lib/theme/theme";

// Renders outside the locale layout, so it brings the page itself, the theme, the fonts and what GAIA needs.
export default function PageNotFound() {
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
