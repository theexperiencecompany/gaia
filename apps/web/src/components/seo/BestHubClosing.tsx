import { surfaceVariants } from "@shared/cards/surface";
import Link from "next/link";
import FAQAccordion from "@/components/seo/FAQAccordion";
import { canonicalHref } from "@/lib/canonicalLinks";
import type { BestHubConfigProps } from "./BestHubSections";
import { BrandIcon } from "./BrandIcon";

export function BestHubPick({ config }: BestHubConfigProps) {
  return (
    <section className={surfaceVariants({ size: "lg", className: "mb-16" })}>
      <h2 className="mb-4 flex items-center gap-2.5 text-2xl font-semibold text-ink-strong">
        <BrandIcon name="GAIA" slug="gaia" size={24} decorative />
        <span>Our pick: GAIA</span>
      </h2>
      <p className="mb-4 text-lg leading-relaxed text-ink-body">
        {config.pickBody}
      </p>
      <div className="flex flex-wrap gap-4 text-sm">
        {config.pickLinks.map((link) => (
          <Link
            key={link.href}
            href={canonicalHref(link.href)}
            className="text-ink-muted underline underline-offset-2 hover:text-ink"
          >
            {link.label}
          </Link>
        ))}
      </div>
    </section>
  );
}

export function BestHubFaq({ config }: BestHubConfigProps) {
  return (
    <section className="mb-16">
      <h2 className="mb-6 text-3xl font-semibold text-ink-strong">
        Common questions
      </h2>
      <FAQAccordion faqs={config.faqs} />
    </section>
  );
}
