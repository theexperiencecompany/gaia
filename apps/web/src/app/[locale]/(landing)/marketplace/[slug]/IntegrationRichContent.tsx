"use client";

import { ArrowRight02Icon } from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import Link from "next/link";
import FAQAccordion from "@/components/seo/FAQAccordion";
import { LinkButton } from "@/components/shared/LinkButton";
import type { PublicIntegrationResponse } from "@/features/integrations/types";

interface IntegrationRichContentProps {
  readonly integration: PublicIntegrationResponse;
  readonly comparisonSlug?: string;
  readonly alternativeSlug?: string;
  /** The marketplace directory page that lists this integration. */
  readonly directoryHref: string;
}

export function IntegrationRichContent({
  integration,
  comparisonSlug,
  alternativeSlug,
  directoryHref,
}: IntegrationRichContentProps) {
  const howItWorks = integration.content?.howItWorks ?? [];
  const faqs = integration.content?.faqs ?? [];
  const { name, category } = integration;
  const categoryLabel = category.charAt(0).toUpperCase() + category.slice(1);

  return (
    <div className="space-y-12 mt-4">
      {howItWorks.length > 0 && (
        <section
          className={surfaceVariants({
            tone: "panel",
            size: "lg",
            className: "space-y-6",
          })}
        >
          <div>
            <h2 className="text-2xl font-semibold text-foreground mb-2">
              How it works
            </h2>
            <p className="text-ink-muted text-sm leading-relaxed">
              Set up the automation in three simple steps, no code required.
            </p>
          </div>
          <ol className="space-y-4">
            {howItWorks.map(({ title, body }, index) => (
              <li key={title} className="flex gap-5">
                <div className="flex-shrink-0 flex items-start pt-0.5">
                  <span className="h-8 w-8 rounded-full bg-accent-soft flex items-center justify-center text-accent text-sm font-medium">
                    {index + 1}
                  </span>
                </div>
                <div>
                  <p className="text-ink font-medium text-sm mb-1">{title}</p>
                  <p className="text-ink-muted text-sm leading-relaxed">
                    {body}
                  </p>
                </div>
              </li>
            ))}
          </ol>
        </section>
      )}

      {faqs.length > 0 && (
        <section
          className={surfaceVariants({
            tone: "panel",
            size: "lg",
            className: "space-y-4",
          })}
        >
          <div>
            <h2 className="text-2xl font-semibold text-foreground mb-2">
              Frequently asked questions
            </h2>
            <p className="text-ink-muted text-sm leading-relaxed">
              Everything you need to know about connecting it to GAIA.
            </p>
          </div>
          <FAQAccordion faqs={faqs} />
        </section>
      )}

      {/* Section 4: Related integrations CTA */}
      <section
        className={surfaceVariants({
          tone: "panel",
          size: "lg",
          className: "space-y-4",
        })}
      >
        <h2 className="text-2xl font-semibold text-foreground">
          GAIA connects this integration with your entire stack
        </h2>
        <p className="text-ink-muted text-sm leading-relaxed max-w-2xl">
          This integration is just one piece of the puzzle. GAIA integrates with
          the rest of your tools across {categoryLabel.toLowerCase()},
          communication, productivity, and more, letting you build cross-tool
          automations in plain English without writing a single line of code.
        </p>
        <LinkButton variant="accent-soft" href={directoryHref}>
          Browse all integrations
          <ArrowRight02Icon className="h-3.5 w-3.5" aria-hidden="true" />
        </LinkButton>
      </section>

      {/* Cross-links to comparison and alternative guides when they exist */}
      {(comparisonSlug || alternativeSlug) && (
        <div className="space-y-2 border-t border-line pt-4 text-sm text-ink-faint">
          {comparisonSlug && (
            <p>
              Evaluating your options?{" "}
              <Link
                href={`/compare/${comparisonSlug}`}
                className="text-ink-muted underline underline-offset-2 hover:text-ink"
              >
                Compare GAIA vs {name}
              </Link>
            </p>
          )}
          {alternativeSlug && (
            <p>
              Looking to switch?{" "}
              <Link
                href={`/alternative-to/${alternativeSlug}`}
                className="text-ink-muted underline underline-offset-2 hover:text-ink"
              >
                Best {name} alternative guide
              </Link>
            </p>
          )}
        </div>
      )}
    </div>
  );
}
