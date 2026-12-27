import { getImageProps, type ImageProps } from "next/image";
import { artUrl } from "@/features/mascot/config/art";

/** About as wide as a tile's picture gets, so that is the size fetched. */
const PICTURE_PX = 88;

/** A tile's picture, as next/image takes it. */
export const tilePicture = (picture: string): ImageProps => ({
  src: artUrl(picture),
  alt: "",
  width: PICTURE_PX,
  height: PICTURE_PX,
});

/** Fetch tiles' pictures before the tiles are there. */
export function preloadTiles(pictures: readonly string[]) {
  for (const picture of pictures) {
    const { src, srcSet } = getImageProps(tilePicture(picture)).props;
    const image = new window.Image();
    if (srcSet) image.srcset = srcSet;
    image.src = src;
  }
}
