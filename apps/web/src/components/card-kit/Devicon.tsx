import { useEffect } from "react";
import { ensureDeviconStylesheet } from "@/features/chat/components/code-block/languageIcons";

interface DeviconProps {
  /** The logo's devicon class. */
  icon: string;
  /** A black or white logo, drawn in zinc so it reads on a dark tile. */
  isMonochrome?: boolean;
  label: string;
}

/** A program's logo from the devicon font. */
export function Devicon({
  icon,
  isMonochrome = false,
  label,
}: Readonly<DeviconProps>) {
  useEffect(ensureDeviconStylesheet, []);
  return (
    <i
      className={`flex size-[21px] items-center justify-center text-[17px] leading-none ${icon} ${isMonochrome ? "text-zinc-100" : "colored"}`}
      role="img"
      aria-label={label}
    />
  );
}
