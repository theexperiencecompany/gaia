import { SparklesIcon } from "@icons";
import { cn } from "@/lib/utils";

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
}

/** A paid mention that blends into the article and tags its link as sponsored for search engines. */
export function SponsoredPlacement({
  placement,
  className,
}: SponsoredPlacementProps) {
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
