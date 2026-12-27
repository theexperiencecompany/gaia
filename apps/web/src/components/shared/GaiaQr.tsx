import { QRCode } from "react-qrcode-logo";

interface GaiaQrProps {
  value: string;
  size: number;
  /** The picture in the middle. */
  logo: string;
  logoSize: number;
  /** Joined dots, for a long value a camera has to read off a screen: a third more reads from Apple's reader, over three times as many from ZXing. */
  isDense?: boolean;
}

/** A dotted QR code with GAIA in the middle. */
export function GaiaQr({
  value,
  size,
  logo,
  logoSize,
  isDense = false,
}: Readonly<GaiaQrProps>) {
  return (
    <QRCode
      value={value}
      size={size}
      quietZone={0}
      qrStyle={isDense ? "fluid" : "dots"}
      eyeRadius={isDense ? 8 : 14}
      ecLevel={isDense ? "M" : "Q"}
      logoImage={logo}
      logoWidth={logoSize}
      logoHeight={logoSize}
      logoPadding={4}
      logoPaddingStyle="circle"
      removeQrCodeBehindLogo
    />
  );
}
