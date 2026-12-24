import { surfaceVariants } from "@shared/cards/surface";
import FAQAccordion from "@/components/seo/FAQAccordion";
import { SiteLink } from "@/components/seo/SiteLink";
import type {
  GuideFaq,
  GuideLink,
} from "@/features/guides/data/guidesData.types";

export function GuideFaqSection({ faqs }: { readonly faqs: GuideFaq[] }) {
  return (
    <section className="mb-16">
      <h2 className="mb-6 text-3xl font-semibold text-ink-strong">
        Common questions
      </h2>
      <FAQAccordion faqs={faqs} />
    </section>
  );
}

export function GuideRelatedLinks({
  links,
}: {
  readonly links: readonly GuideLink[];
}) {
  return (
    <section className="mb-16">
      <h2 className="mb-6 text-3xl font-semibold text-ink-strong">
        Keep reading
      </h2>
      <div className="grid gap-4 sm:grid-cols-2">
        {links.map((link) => (
          <SiteLink
            key={link.href}
            href={link.href}
            className={surfaceVariants({
              className: "group transition-colors hover:bg-card-hover",
            })}
          >
            <h3 className="mb-2 text-lg font-semibold text-ink-strong transition-colors group-hover:text-accent">
              {link.label}
            </h3>
            <p className="text-sm leading-relaxed text-ink-muted">
              {link.description}
            </p>
          </SiteLink>
        ))}
      </div>
    </section>
  );
}
