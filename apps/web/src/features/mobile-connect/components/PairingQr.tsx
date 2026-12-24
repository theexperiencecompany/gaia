import { Spinner } from "@heroui/react";
import { QRCode } from "react-qrcode-logo";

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
        <QRCode
          value={value}
          size={QR_SIZE}
          quietZone={0}
          qrStyle="dots"
          eyeRadius={14}
          ecLevel="Q"
          logoImage="/images/logos/logo.webp"
          logoWidth={LOGO_SIZE}
          logoHeight={LOGO_SIZE}
          logoPadding={4}
          logoPaddingStyle="circle"
          removeQrCodeBehindLogo
        />
      ) : (
        <Spinner />
      )}
    </div>
  );
}
