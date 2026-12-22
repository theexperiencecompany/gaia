import Image from "next/image";
import { cn } from "@/lib/utils";

interface GaiaWordmarkProps {
  width: number;
  height: number;
  alt?: string;
  className?: string;
  style?: React.CSSProperties;
  priority?: boolean;
}

/** The GAIA logo with its name, white on dark surfaces and ink on light ones, whichever the surface behind it is. */
export function GaiaWordmark({
  alt = "GAIA",
  className,
  priority,
  ...size
}: Readonly<GaiaWordmarkProps>) {
  return (
    <>
      <Image
        {...size}
        src="/images/logos/text_w_logo_white.webp"
        alt={alt}
        priority={priority}
        className={cn("show-on-dark", className)}
      />
      <Image
        {...size}
        src="/images/logos/text_w_logo_black.webp"
        alt={alt}
        className={cn("show-on-light", className)}
      />
    </>
  );
}
