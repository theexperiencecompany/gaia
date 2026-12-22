import Image from "next/image";
import { NameTip } from "@/features/mascot/components/NameTip";
import { cn } from "@/lib/utils";

interface LookTileProps {
  label: string;
  src: string;
  isSelected: boolean;
  onPress: () => void;
}

/** One skin or accessory to pick, as its picture. */
export function LookTile({ label, src, isSelected, onPress }: LookTileProps) {
  return (
    <NameTip name={label}>
      <button
        type="button"
        aria-label={label}
        aria-pressed={isSelected}
        onClick={onPress}
        className={cn(
          "flex aspect-square w-full cursor-pointer items-center justify-center rounded-2xl p-1.5 outline-accent transition-[background-color,scale] duration-150 active:scale-95",
          isSelected
            ? "bg-accent/20 ring-2 ring-accent ring-inset"
            : "bg-zinc-800 hover:bg-zinc-700",
        )}
      >
        <Image
          src={src}
          alt=""
          width={320}
          height={320}
          unoptimized
          loading="lazy"
          draggable={false}
          className="size-full object-contain"
        />
      </button>
    </NameTip>
  );
}
