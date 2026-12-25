import { QrCode01Icon } from "@/components/icons";
import type { ScanIconProps } from "./ScanIcon.types";

/** Scanning a code, where the system has no picture of its own for it. */
export const ScanIcon = ({ size, color }: ScanIconProps) => (
  <QrCode01Icon size={size} color={color} />
);
