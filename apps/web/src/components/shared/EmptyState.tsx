import Image from "next/image";
import type { ReactNode } from "react";
import type { GaiaPose } from "@/config/gaiaPoses";
import { getImageDimensions } from "@/lib/imageDimensions";
import { cn } from "@/lib/utils";

interface EmptyStateProps {
  title: string;
  description?: ReactNode;
  /** What GAIA is doing about it. The default looks into an empty box, for a search that found nothing. */
  pose?: GaiaPose;
  /** "page" for a whole page or tab, "card" inside a card or window, "line" for words alone, in a menu or a list. */
  size?: "page" | "card" | "line";
  /** The way out: a button, usually. */
  children?: ReactNode;
  className?: string;
}

/** Every place with nothing in it yet, or nothing found. While it is still loading, show that instead. */
export function EmptyState({
  title,
  description,
  pose = "box",
  size = "page",
  children,
  className,
}: Readonly<EmptyStateProps>) {
  if (size === "line") {
    return (
      <p
        className={cn(
          "px-2 py-4 text-center text-xs text-ink-faint",
          className,
        )}
      >
        {title}
      </p>
    );
  }
  const isCard = size === "card";
  const src = `/images/gaia/${pose}.webp`;
  return (
    <div
      className={cn(
        "flex flex-col items-center text-center",
        isCard ? "px-4 py-7" : "px-6 py-14",
        className,
      )}
    >
      <Image
        {...getImageDimensions(src)}
        src={src}
        alt=""
        sizes="160px"
        className={cn("w-auto select-none", isCard ? "h-20" : "h-32")}
      />
      <h2
        className={
          isCard
            ? "mt-4 text-sm font-medium text-ink-strong"
            : "title-part mt-5"
        }
      >
        {title}
      </h2>
      {description && (
        <p
          className={cn(
            "mt-1.5 max-w-xs text-pretty text-ink-muted",
            isCard ? "text-xs" : "text-sm",
          )}
        >
          {description}
        </p>
      )}
      {children && <div className="mt-5">{children}</div>}
    </div>
  );
}
