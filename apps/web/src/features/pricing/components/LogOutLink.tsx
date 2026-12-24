"use client";

import { GaiaButton } from "@/components/shared/GaiaButton";

/** The wall's quiet way out of the account. */
export function LogOutLink({ onLogout }: Readonly<{ onLogout: () => void }>) {
  return (
    <GaiaButton
      variant="text"
      size="sm"
      tone="faint"
      hoverTone="body"
      inset="none"
      className="text-xs data-[hover=true]:underline"
      onPress={() => onLogout()}
    >
      Log out
    </GaiaButton>
  );
}
