import type { ReactNode } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";

/** One time to be asked again at: what it is called, and its hour. */
export function LaterRow({
  icon,
  label,
  when,
  onPress,
}: {
  icon: ReactNode;
  label: string;
  when?: string;
  onPress: () => void;
}) {
  return (
    <GaiaButton
      variant="row"
      inset="none"
      fullWidth
      onPress={onPress}
      className="h-11 min-w-0"
    >
      <span className="flex w-full items-center gap-3 px-2.5 text-sm font-normal @xs:text-base">
        <span className="text-ink-muted">{icon}</span>
        <span className="text-ink">{label}</span>
        {when && <span className="ml-auto text-ink-faint">{when}</span>}
      </span>
    </GaiaButton>
  );
}
