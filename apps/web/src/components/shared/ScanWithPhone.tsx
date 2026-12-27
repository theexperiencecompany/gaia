import type { ReactNode } from "react";
import { PairingQr } from "@/components/shared/PairingQr";
import { BOT_PLATFORM_ICONS, type BotPlatform } from "@/config/botPlatforms";

interface ScanWithPhoneProps {
  /** Null while the code is on its way. */
  value: string | null;
  label: string;
  platform: BotPlatform;
  children: ReactNode;
}

/** A QR code and what to do once it is scanned. Not shown on a phone, which cannot scan its own screen. */
export function ScanWithPhone({
  value,
  label,
  platform,
  children,
}: Readonly<ScanWithPhoneProps>) {
  return (
    <div className="hidden flex-col items-center gap-3 sm:flex">
      <PairingQr
        value={value}
        label={label}
        appIcon={BOT_PLATFORM_ICONS[platform]}
      />
      <p className="max-w-72 text-pretty text-center text-sm text-ink-muted">
        {children}
      </p>
    </div>
  );
}
