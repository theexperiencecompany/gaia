import { QRCode } from "react-qrcode-logo";

interface GaiaQrProps {
  value: string;
  size: number;
  /** The picture in the middle. */
  logo: string;
  logoSize: number;
}

/** A dotted QR code with GAIA in the middle. */
export function GaiaQr({ value, size, logo, logoSize }: Readonly<GaiaQrProps>) {
  return (
    <QRCode
      value={value}
      size={size}
      quietZone={0}
      qrStyle="dots"
      eyeRadius={14}
      ecLevel="Q"
      logoImage={logo}
      logoWidth={logoSize}
      logoHeight={logoSize}
      logoPadding={4}
      logoPaddingStyle="circle"
      removeQrCodeBehindLogo
    />
  );
}
