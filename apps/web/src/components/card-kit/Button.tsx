import type { ComponentProps } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";

/** The cards' button. The phone app draws its corners from shape; here every button already has round ends. */
export function Button({
  shape: _shape,
  ...props
}: ComponentProps<typeof GaiaButton> & { shape?: "pill" | "xl" }) {
  return <GaiaButton {...props} />;
}
