import Image from "next/image";
import { Press } from "@/components/card-kit/press";
import { NameTip } from "@/features/mascot/components/NameTip";
import { artUrl } from "@/features/mascot/config/art";
import { cn } from "@/lib/utils";

interface LookTileProps {
  label: string;
  /** Its picture in the shared art folder. */
  picture: string;
  isSelected: boolean;
  onPress: () => void;
}

/** One skin or accessory to pick, as its picture. */
export function LookTile({
  label,
  picture,
  isSelected,
  onPress,
}: Readonly<LookTileProps>) {
  return (
    <NameTip name={label}>
      <Press
        aria-label={label}
        aria-pressed={isSelected}
        onPress={onPress}
        className={cn(
          "flex aspect-square w-full items-center justify-center rounded-2xl p-1.5 transition-[background-color,scale] duration-150 active:scale-95",
          isSelected
            ? "bg-accent-soft inset-ring-2 inset-ring-accent"
            : "bg-inset hover:bg-control",
        )}
      >
        <Image
          src={artUrl(picture)}
          alt=""
          width={320}
          height={320}
          unoptimized
          loading="lazy"
          draggable={false}
          className="size-full object-contain"
        />
      </Press>
    </NameTip>
  );
}
