import { SparklesIcon } from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import Link from "next/link";
import { BrandIcon } from "./BrandIcon";

const LINK_CLASS =
  "text-ink-body underline underline-offset-2 hover:text-ink-strong";

/** The disclosure next to a paid entry's name, wherever the entry appears. */
export function SponsoredTag({ label }: { readonly label: string }) {
  return (
    <span className="inline-flex items-center gap-1 text-xs font-medium text-ink-faint">
      <SparklesIcon aria-hidden className="size-3.5" />
      {label}
    </span>
  );
}

interface PickCardProps {
  readonly id?: string;
  readonly name: string;
  readonly slug: string;
  readonly tagline: string;
  readonly paragraphs: readonly string[];
  /** Sponsored links open in a new tab and are tagged as paid for search engines. */
  readonly links: readonly {
    readonly href: string;
    readonly label: string;
    readonly sponsored: boolean;
  }[];
  readonly rankLabel?: string;
  readonly sponsoredLabel?: string;
  /** The card's title level, so it continues the page's heading outline. */
  readonly headingLevel: "h2" | "h3";
}

/** One product's card: name and logo, a tagline, a few paragraphs and its links. */
export function PickCard({
  id,
  name,
  slug,
  tagline,
  paragraphs,
  links,
  rankLabel,
  sponsoredLabel,
  headingLevel: Heading,
}: PickCardProps) {
  return (
    <section
      id={id}
      className={surfaceVariants({
        size: "lg",
        className: "rounded-[2rem] scroll-mt-32",
      })}
    >
      {(rankLabel || sponsoredLabel) && (
        <p className="mb-1 flex items-center gap-3 text-sm text-ink-faint">
          {rankLabel && <span>{rankLabel}</span>}
          {sponsoredLabel && <SponsoredTag label={sponsoredLabel} />}
        </p>
      )}
      <Heading className="mb-1 flex items-center gap-2.5 text-2xl font-semibold text-ink-strong">
        <BrandIcon name={name} slug={slug} size={24} decorative />
        <span>{name}</span>
      </Heading>
      <p className="mb-4 text-sm text-ink-faint">{tagline}</p>
      <div className="mb-6 space-y-4 leading-relaxed text-ink-body">
        {paragraphs.map((paragraph) => (
          <p key={paragraph}>{paragraph}</p>
        ))}
      </div>
      <div className="flex flex-wrap gap-x-6 gap-y-2 text-sm">
        {links.map((link) =>
          link.sponsored ? (
            <a
              key={link.href}
              href={link.href}
              target="_blank"
              rel="sponsored noopener noreferrer"
              className={LINK_CLASS}
            >
              {link.label}
            </a>
          ) : (
            <Link key={link.href} href={link.href} className={LINK_CLASS}>
              {link.label}
            </Link>
          ),
        )}
      </div>
    </section>
  );
}
