import Image, { getImageProps, type ImageProps } from "next/image";
import { memo } from "react";
import { Press } from "@/components/card-kit/press";
import { NameTip } from "@/features/mascot/components/NameTip";
import { artUrl } from "@/features/mascot/config/art";
import { cn } from "@/lib/utils";

/** About as wide as a tile's picture gets, so that is the size fetched. */
const PICTURE_PX = 88;

const pictureProps = (picture: string): ImageProps => ({
  src: artUrl(picture),
  alt: "",
  width: PICTURE_PX,
  height: PICTURE_PX,
});

/** Fetch tiles' pictures before the tiles are there. */
export function preloadTiles(pictures: readonly string[]) {
  for (const picture of pictures) {
    const { src, srcSet } = getImageProps(pictureProps(picture)).props;
    const image = new window.Image();
    if (srcSet) image.srcset = srcSet;
    image.src = src;
  }
}

interface LookTileProps<Id extends string> {
  id: Id;
  label: string;
  /** Its picture in the shared art folder. */
  picture: string;
  isSelected: boolean;
  /** Keep the identity of both between renders: a pick then draws again only the tiles it changes. */
  onPick: (id: Id) => void;
  /** Hears that it may be picked next. */
  onNear: (id: Id) => void;
}

function Tile<Id extends string>({
  id,
  label,
  picture,
  isSelected,
  onPick,
  onNear,
}: Readonly<LookTileProps<Id>>) {
  return (
    <NameTip name={label}>
      <Press
        aria-label={label}
        aria-pressed={isSelected}
        onPress={() => onPick(id)}
        onPointerEnter={() => onNear(id)}
        onFocus={() => onNear(id)}
        className={cn(
          "flex aspect-square w-full items-center justify-center rounded-2xl p-1.5 transition-[background-color,scale] duration-150 active:scale-95",
          isSelected
            ? "bg-accent-soft inset-ring-2 inset-ring-accent"
            : "bg-inset hover:bg-control",
        )}
      >
        <Image
          {...pictureProps(picture)}
          alt=""
          loading="lazy"
          draggable={false}
          className="size-full object-contain"
        />
      </Press>
    </NameTip>
  );
}

/** One skin or accessory to pick, as its picture. */
export const LookTile = memo(Tile) as typeof Tile;
