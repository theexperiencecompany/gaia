import Image from "next/image";
import type { GaiaPose } from "@/config/gaiaPoses";
import { getImageDimensions } from "@/lib/imageDimensions";
import { cn } from "@/lib/utils";

interface PageGaiaProps {
  pose: GaiaPose;
  /** Over a title that starts at the left edge, instead of centred. */
  isLeft?: boolean;
}

/** GAIA over a page's title. */
export function PageGaia({ pose, isLeft = false }: Readonly<PageGaiaProps>) {
  const src = `/images/gaia/${pose}.webp`;
  return (
    <Image
      {...getImageDimensions(src)}
      src={src}
      alt=""
      priority
      sizes="200px"
      className={cn(
        "mb-6 h-36 w-auto select-none sm:h-42",
        !isLeft && "mx-auto",
      )}
    />
  );
}
