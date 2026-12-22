"use client";

import { useTheme } from "@/lib/theme/theme";

/**
 * The status page's own badge, in the page's theme. A cross-origin frame: `ph-no-capture`
 * stops PostHog from reaching into it, which throws a SecurityError, and the badge is static
 * HTML with one target="_blank" link, so popups are the only capability it gets.
 */
export function StatusBadge() {
  const theme = useTheme();
  return (
    <iframe
      src={`https://status.heygaia.io/badge?theme=${theme}`}
      title="GAIA API Status"
      className="ph-no-capture sm:justify-self-start"
      scrolling="no"
      height={30}
      width={186}
      sandbox="allow-popups"
      style={{ colorScheme: "normal" }}
    />
  );
}
