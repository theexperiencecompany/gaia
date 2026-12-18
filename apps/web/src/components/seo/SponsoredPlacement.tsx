import { SparklesIcon } from "@icons";
import { cn } from "@/lib/utils";
import { BrandIcon } from "./BrandIcon";

export interface SponsoredPlacementData {
  readonly label: string;
  readonly name: string;
  /** Key of the sponsor's logo in brandLogos. */
  readonly slug: string;
  /** Follows the linked name; Latin locales include a leading space, CJK locales attach the particle directly. */
  readonly description?: string;
  readonly href: string;
}

interface SponsoredPlacementProps {
  readonly placement: SponsoredPlacementData;
  readonly className?: string;
  readonly rank?: number;
  readonly variant?: "inline" | "list";
}

/** A paid mention that blends into the article and tags its link as sponsored for search engines. */
export function SponsoredPlacement({
  placement,
  className,
  rank,
  variant = "inline",
}: SponsoredPlacementProps) {
  if (variant === "list") {
    return (
      <span
        className={cn(
          "inline-flex flex-wrap items-baseline gap-x-2",
          className,
        )}
      >
        <span className="inline-flex items-center gap-2">
          {rank !== undefined && <span className="text-zinc-500">{rank}.</span>}
          <BrandIcon
            name={placement.name}
            slug={placement.slug}
            size={16}
            decorative
          />
          <a
            href={placement.href}
            target="_blank"
            rel="sponsored noopener noreferrer"
            className="underline underline-offset-2 hover:text-zinc-200"
          >
            {placement.name}
          </a>
        </span>
        <span className="inline-flex items-center gap-1 text-xs font-medium text-zinc-500">
          <SparklesIcon aria-hidden className="size-3.5" />
          {placement.label}
        </span>
      </span>
    );
  }

  return (
    <p
      className={cn(
        "flex items-start gap-2.5 text-base leading-relaxed text-zinc-400",
        className,
      )}
    >
      <SparklesIcon
        aria-hidden
        className="mt-1 size-4 shrink-0 text-zinc-500"
      />
      <span>
        <span className="font-medium text-zinc-300">{placement.label}:</span>{" "}
        <a
          href={placement.href}
          target="_blank"
          rel="sponsored noopener noreferrer"
          className="font-semibold text-zinc-100 underline decoration-zinc-600 underline-offset-2 transition-colors hover:text-white"
        >
          {placement.name}
        </a>
        {placement.description}
      </span>
    </p>
  );
}
