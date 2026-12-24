"use client";

import { surfaceVariants } from "@shared/cards/surface";
import { GaiaButton } from "@/components/shared/GaiaButton";

interface ConnectBrowserBannerProps {
  onConnect: () => void;
}

/** One-line entry point to importing more logins, shown above a non-empty
 * saved-sites list. The empty state carries its own CTA instead. */
export function ConnectBrowserBanner({
  onConnect,
}: Readonly<ConnectBrowserBannerProps>) {
  return (
    <div
      className={surfaceVariants({
        pad: "none",
        className: "flex items-center justify-between gap-3 px-4 py-3",
      })}
    >
      <p className="truncate text-sm text-ink-body">
        Import logins from your computer's browser.
      </p>
      <GaiaButton
        size="sm"
        className="shrink-0"
        onPress={onConnect}
        variant="primary"
      >
        Import
      </GaiaButton>
    </div>
  );
}
