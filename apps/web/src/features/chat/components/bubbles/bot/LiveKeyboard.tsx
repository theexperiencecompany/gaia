"use client";

import { KeyboardIcon } from "@icons";
import { GaiaButton } from "@/components/shared/GaiaButton";
import type { LiveBrowser } from "@/features/browser/hooks/useLiveBrowser";

interface LiveKeyboardProps {
  live: Pick<LiveBrowser, "openKeyboard">;
  className?: string;
}

/**
 * Raises a phone's keyboard by hand, for a field a tap did not open it on: one inside
 * another site's frame, which the host cannot see. It types into LiveScreen's hidden input.
 */
export function LiveKeyboard({ live, className }: Readonly<LiveKeyboardProps>) {
  return (
    <GaiaButton
      shape="pill"
      size="sm"
      variant="default-soft"
      className={className}
      onPress={live.openKeyboard}
    >
      <KeyboardIcon className="size-4" />
      Keyboard
    </GaiaButton>
  );
}
