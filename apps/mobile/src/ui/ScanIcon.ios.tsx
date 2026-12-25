import { SymbolView } from "expo-symbols";
import type { ScanIconProps } from "./ScanIcon.types";

/** Scanning a code, by the picture the iPhone's own camera uses: the founder's one exception to GAIA's icons. */
export const ScanIcon = ({ size, color }: ScanIconProps) => (
  <SymbolView
    name="qrcode.viewfinder"
    size={size}
    tintColor={color}
    weight="medium"
  />
);
