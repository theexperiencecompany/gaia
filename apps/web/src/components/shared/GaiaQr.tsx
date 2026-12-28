import { QRCode } from "react-qrcode-logo";

interface GaiaQrProps {
  value: string;
  size: number;
  /** The picture in the middle. */
  logo: string;
  logoSize: number;
  /** Clear space between the picture and the code. */
  logoPadding?: number;
  /** Joined dots, which a camera reads off a screen more easily when the value is long. */
  isDense?: boolean;
}

/** A dotted QR code with a picture in the middle. */
export function GaiaQr({
  value,
  size,
  logo,
  logoSize,
  logoPadding = 4,
  isDense = false,
}: Readonly<GaiaQrProps>) {
  return (
    <QRCode
      value={value}
      size={size}
      quietZone={0}
      qrStyle={isDense ? "fluid" : "dots"}
      eyeRadius={isDense ? 8 : 14}
      // The picture covers part of the code: at "M" up to 1 in 20 could not be read.
      ecLevel="Q"
      logoImage={logo}
      logoWidth={logoSize}
      logoHeight={logoSize}
      logoPadding={logoPadding}
      logoPaddingStyle="circle"
      removeQrCodeBehindLogo
    />
  );
}
