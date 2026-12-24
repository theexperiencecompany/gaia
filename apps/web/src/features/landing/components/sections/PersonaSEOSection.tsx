"use client";

import { surfaceVariants } from "@shared/cards/surface";
import FAQAccordion from "@/components/seo/FAQAccordion";

interface Feature {
  title: string;
  description: string;
}

interface Stat {
  value: string;
  label: string;
}

interface RelatedRole {
  href: string;
  label: string;
  description: string;
}

interface FAQ {
  question: string;
  answer: string;
}

interface PersonaSEOSectionProps {
  persona: string;
  painPoints: string[];
  features: Feature[];
  stats: Stat[];
  faqs: FAQ[];
  relatedRoles: RelatedRole[];
}

export default function PersonaSEOSection({
  persona,
  painPoints,
  features,
  stats,
  faqs,
  relatedRoles,
}: Readonly<PersonaSEOSectionProps>) {
  return (
    <div className="mx-auto max-w-4xl px-6 pb-24 pt-4">
      {/* Stats */}
      <section className="mb-16 grid grid-cols-2 gap-4 sm:grid-cols-4">
        {stats.map((stat) => (
          <div
            key={stat.label}
            className={surfaceVariants({
              tone: "panel",
              className: "text-center",
            })}
          >
            <p className="mb-1 text-2xl font-semibold text-accent">
              {stat.value}
            </p>
            <p className="text-sm text-ink-muted">{stat.label}</p>
          </div>
        ))}
      </section>

      {/* Pain Points */}
      <section className="mb-16">
        <h2 className="mb-6 text-3xl font-semibold text-ink-strong">
          Challenges {persona} Face Every Day
        </h2>
        <div className="space-y-3">
          {painPoints.map((point) => (
            <div
              key={point}
              className={surfaceVariants({
                tone: "panel",
                className: "flex items-start gap-3",
              })}
            >
              <span className="mt-0.5 shrink-0 text-danger">✕</span>
              <p className="leading-relaxed text-ink-body">{point}</p>
            </div>
          ))}
        </div>
      </section>

      {/* Features */}
      <section className="mb-16">
        <h2 className="mb-6 text-3xl font-semibold text-ink-strong">
          How GAIA Helps {persona}
        </h2>
        <div className="grid gap-6 md:grid-cols-2">
          {features.map((feature) => (
            <div
              key={feature.title}
              className={surfaceVariants({ tone: "panel", size: "lg" })}
            >
              <h3 className="mb-3 text-lg font-semibold text-success">
                {feature.title}
              </h3>
              <p className="leading-relaxed text-ink-muted">
                {feature.description}
              </p>
            </div>
          ))}
        </div>
      </section>

      {/* FAQs — page-level FAQPage JSON-LD is emitted by the page
          via generateFAQSchema, fed from the same faqs array. */}
      {faqs.length > 0 && (
        <section className="mb-16">
          <h2 className="mb-6 text-3xl font-semibold text-ink-strong">
            Frequently Asked Questions
          </h2>
          <FAQAccordion faqs={faqs} />
        </section>
      )}

      {/* Related Roles */}
      <section>
        <h2 className="mb-6 text-3xl font-semibold text-ink-strong">
          GAIA for Other Roles
        </h2>
        <div className="grid gap-4 sm:grid-cols-3">
          {relatedRoles.map((relatedRole) => (
            <a
              key={relatedRole.href}
              href={relatedRole.href}
              className={surfaceVariants({
                tone: "panel",
                className: "group transition-colors hover:bg-card-hover",
              })}
            >
              <h3 className="mb-2 text-base font-semibold text-ink-strong transition-colors group-hover:text-accent">
                {relatedRole.label}
              </h3>
              <p className="text-sm leading-relaxed text-ink-muted">
                {relatedRole.description}
              </p>
            </a>
          ))}
        </div>
      </section>
    </div>
  );
}
