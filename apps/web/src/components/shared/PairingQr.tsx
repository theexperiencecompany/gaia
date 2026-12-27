import { Spinner } from "@heroui/react";
import { GaiaQr } from "@/components/shared/GaiaQr";

const QR_SIZE = 220;
const LOGO_SIZE = 40;
/** A macOS icon has clear space around its tile, so it is drawn larger to look the same size. */
const APP_ICON_SIZE = 54;

interface PairingQrProps {
  value: string | null;
  label: string;
  /** The macOS icon of the app the code opens; GAIA's mark without one. */
  appIcon?: string;
}

/** A QR code with the app it opens in the middle, or a spinner until there is a value. */
export function PairingQr({ value, label, appIcon }: Readonly<PairingQrProps>) {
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
          logo={appIcon ?? "/images/logos/logo.webp"}
          logoSize={appIcon ? APP_ICON_SIZE : LOGO_SIZE}
          logoPadding={appIcon ? 1 : 4}
          isDense
        />
      ) : (
        <Spinner />
      )}
    </div>
  );
}
