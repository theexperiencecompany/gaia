import Image, { type ImageProps } from "next/image";
import { BrandIcon } from "./BrandIcon";

/** GAIA's app icon tilted against another tool's, over the title of a page about the two. */
export function VersusLogos({
  name,
  slug,
  loading,
}: {
  readonly name: string;
  readonly slug: string;
  readonly loading: ImageProps["loading"];
}) {
  return (
    <div className="flex items-center -space-x-3">
      <Image
        src="/images/logos/app-icon.webp"
        alt="GAIA logo"
        width={72}
        height={72}
        loading={loading}
        className="relative z-1 -rotate-9"
      />
      <BrandIcon
        name={name}
        slug={slug}
        size={68}
        loading={loading}
        className="rotate-9"
      />
    </div>
  );
}
