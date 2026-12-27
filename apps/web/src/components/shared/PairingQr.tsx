import { Spinner } from "@heroui/react";
import { GaiaQr } from "@/components/shared/GaiaQr";

const QR_SIZE = 220;
const LOGO_SIZE = 40;

interface PairingQrProps {
  value: string | null;
  label: string;
}

/** A dotted QR with GAIA's mark in the middle, or a spinner until there is a value. */
export function PairingQr({ value, label }: Readonly<PairingQrProps>) {
  return (
    <div
      role="img"
      aria-label={label}
      data-testid="connect-phone-qr"
      data-value={value ?? undefined}
      className="flex size-64 items-center justify-center rounded-3xl bg-sheet"
    >
      {value ? (
        <GaiaQr
          value={value}
          size={QR_SIZE}
          logo="/images/logos/logo.webp"
          logoSize={LOGO_SIZE}
          isDense
        />
      ) : (
        <Spinner />
      )}
    </div>
  );
}
