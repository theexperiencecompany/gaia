import Image from "next/image";
import { LivingGaia } from "@/components/shared/LivingGaia";
import type { PagePose } from "@/config/livingPoses";
import { getGaiaPoseDimensions } from "@/lib/gaiaPoseDimensions";
import { cn } from "@/lib/utils";

interface PageGaiaProps {
  pose: PagePose;
  /** Over a title that starts at the left edge, instead of centred. */
  isLeft?: boolean;
}

/** Its height in pixels; a phone shows the same drawing a step smaller. */
const HEIGHT = 168;

/** GAIA over a page's title: its picture first, then alive in the same place. */
export function PageGaia({ pose, isLeft = false }: Readonly<PageGaiaProps>) {
  const src = `/images/gaia/${pose}.webp`;
  const picture = getGaiaPoseDimensions(src);
  const width = Math.round((HEIGHT * picture.width) / picture.height);
  return (
    <div className={cn("mb-6 h-36 w-fit sm:h-42", !isLeft && "mx-auto")}>
      <div
        className={cn(
          "relative max-sm:scale-86",
          isLeft ? "origin-top-left" : "origin-top",
        )}
        style={{ width, height: HEIGHT }}
      >
        <LivingGaia
          pose={pose}
          height={HEIGHT}
          still={
            <Image
              {...picture}
              src={src}
              alt=""
              priority
              sizes="200px"
              // Its blue is a shade stronger than the living one's.
              className="max-w-none saturate-90 select-none"
              style={{ width, height: HEIGHT }}
            />
          }
        />
      </div>
    </div>
  );
}
