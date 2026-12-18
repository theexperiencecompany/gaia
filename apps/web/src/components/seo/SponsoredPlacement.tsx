import { cn } from "@/lib/utils";

export interface SponsoredPlacementData {
  readonly label: string;
  readonly name: string;
  readonly tagline: string;
  readonly description: string;
  readonly href: string;
  readonly ctaLabel: string;
}

interface SponsoredPlacementProps {
  readonly placement: SponsoredPlacementData;
  readonly className?: string;
}

/** A labeled paid placement, kept outside editorial rankings and tagged as sponsored for search engines. */
export function SponsoredPlacement({
  placement,
  className,
}: SponsoredPlacementProps) {
  return (
    <aside
      aria-label={placement.label}
      className={cn("rounded-3xl bg-zinc-800 p-8", className)}
    >
      <p className="mb-3 text-sm text-zinc-500">{placement.label}</p>
      <h2 className="mb-1 text-2xl font-semibold text-white">
        {placement.name}
      </h2>
      <p className="mb-4 text-sm text-zinc-500">{placement.tagline}</p>
      <p className="mb-6 leading-relaxed text-zinc-300">
        {placement.description}
      </p>
      <a
        href={placement.href}
        target="_blank"
        rel="sponsored noopener noreferrer"
        className="inline-flex items-center rounded-full bg-accent px-6 py-3 text-sm font-medium text-black transition-opacity hover:opacity-90"
      >
        {placement.ctaLabel}
      </a>
    </aside>
  );
}
