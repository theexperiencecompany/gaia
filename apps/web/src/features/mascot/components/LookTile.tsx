import Image from "next/image";
import { memo } from "react";
import { Press } from "@/components/card-kit/press";
import { NameTip } from "@/features/mascot/components/NameTip";
import { tilePicture } from "@/features/mascot/lib/tilePicture";
import { cn } from "@/lib/utils";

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
          {...tilePicture(picture)}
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
