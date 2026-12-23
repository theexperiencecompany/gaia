import ProgressiveImage from "@/components/ui/ProgressiveImage";

/** The homepage hero's picture, filling its parent; the sign-in, welcome and redirect screens share it. */
export function HeroWallpaper() {
  return (
    <ProgressiveImage
      webpSrc="/images/wallpapers/ethereal_alpine_valley.webp"
      alt=""
      priority
      sizes="100vw"
    />
  );
}
