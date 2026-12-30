import poseDimensions from "./gaia-pose-dimensions.generated.json";

export interface ImageDimensions {
  width: number;
  height: number;
}

const POSE_DIMENSIONS = poseDimensions as Record<string, ImageDimensions>;
const FALLBACK: ImageDimensions = { width: 512, height: 512 };

/**
 * Resolve a `/images/gaia/<pose>.webp` asset to its intrinsic pixel size
 * without pulling the full site-wide `image-dimensions.generated.json` (72 KB)
 * into every authenticated app route.
 */
export function getGaiaPoseDimensions(src: string): ImageDimensions {
  return POSE_DIMENSIONS[src] ?? FALLBACK;
}
