"use client";

import { CircleArrowLeft02Icon } from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import * as m from "motion/react-m";
import Link from "next/link";
import FAQAccordion from "@/components/seo/FAQAccordion";
import { PageGaia } from "@/components/shared/PageGaia";
import FinalSection from "@/features/landing/components/sections/FinalSection";
import GetStartedButton from "@/features/landing/components/shared/GetStartedButton";
import {
  CATEGORY_COLORS,
  type FeatureData,
  getFeatureBySlug,
} from "@/features/landing/data/featuresData";
import { FeatureDemoWrapper } from "./FeatureDemoWrapper";
import { FeatureIcon } from "./FeatureIcon";

interface Props {
  feature: FeatureData;
}

const ease = [0.22, 1, 0.36, 1] as const;

function SectionLabel({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <p className="mb-3 text-[15px] font-medium text-ink-muted">{children}</p>
  );
}

function SectionHeading({ children }: Readonly<{ children: React.ReactNode }>) {
  return <h2 className="title-section mb-4">{children}</h2>;
}

function SectionSubtitle({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  return (
    <p className="mb-12 text-lg leading-relaxed text-ink-muted">{children}</p>
  );
}

export function FeatureDetailClient({ feature }: Readonly<Props>) {
  const categoryColor = CATEGORY_COLORS[feature.category];

  return (
    <div className="w-full min-h-screen">
      <div className="pt-28">
        {/* Back link */}
        <div className="mx-auto max-w-6xl px-6">
          <Link
            href="/features"
            className="flex items-center gap-1 py-1 text-xs text-ink-body transition-colors hover:text-ink-strong"
          >
            <CircleArrowLeft02Icon width={16} height={16} /> All features
          </Link>
        </div>

        {/* Hero text */}
        <section className="mx-auto max-w-4xl px-6 py-12 text-center">
          <PageGaia pose={feature.pose} />
          <p className="mb-3 text-[15px] font-medium text-ink-muted">
            {feature.category}
          </p>
          <m.h1
            initial={{ opacity: 0, y: 24 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.7, ease, delay: 0.1 }}
            className="title-page mb-6"
          >
            {feature.headline}
          </m.h1>
          <m.p
            initial={{ opacity: 0, y: 24 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.7, ease, delay: 0.2 }}
            className="mx-auto mb-10 max-w-2xl text-balance text-lg leading-relaxed text-ink-muted md:text-xl"
          >
            {feature.subheadline}
          </m.p>
          <m.div
            initial={{ opacity: 0, y: 16 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.7, ease, delay: 0.3 }}
          >
            <GetStartedButton text="Get started" size="lg" />
          </m.div>
        </section>

        {/* Demo */}
        <m.div
          initial={{ opacity: 0, y: 24 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.6, ease, delay: 0.4 }}
          className="mx-auto max-w-4xl px-6 pb-20"
        >
          <div className={surfaceVariants({ className: "rounded-[2rem]" })}>
            <div
              className={surfaceVariants({
                tone: "inset",
                className: "md:p-6",
              })}
            >
              <FeatureDemoWrapper demoComponent={feature.demoComponent} />
            </div>
          </div>
        </m.div>
      </div>

      {/* Benefits */}
      <m.section
        initial={{ opacity: 0, y: 24 }}
        whileInView={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.5 }}
        viewport={{ once: true }}
        className="max-w-6xl mx-auto px-6 py-20 text-center"
      >
        <SectionLabel>{feature.category}</SectionLabel>
        <SectionHeading>Key capabilities</SectionHeading>
        <SectionSubtitle>What makes {feature.title} powerful.</SectionSubtitle>
        <div className="grid grid-cols-1 md:grid-cols-3 gap-4 text-left">
          {feature.benefits.map((benefit) => (
            <div
              key={benefit.title}
              className={surfaceVariants({
                size: "lg",
                className: "rounded-[2rem]",
              })}
            >
              <div
                className={`mb-5 flex size-11 items-center justify-center rounded-2xl ${categoryColor.bg}`}
              >
                <FeatureIcon
                  name={benefit.icon}
                  size={26}
                  className={categoryColor.icon}
                />
              </div>
              <h3 className="text-[17px] font-medium text-ink-strong mb-2">
                {benefit.title}
              </h3>
              <p className="text-[15px] leading-relaxed text-ink-muted">
                {benefit.description}
              </p>
            </div>
          ))}
        </div>
      </m.section>

      {/* How it works */}
      {feature.howItWorks && (
        <m.section
          initial={{ opacity: 0, y: 24 }}
          whileInView={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.5 }}
          viewport={{ once: true }}
          className="max-w-4xl mx-auto px-6 py-20 text-center"
        >
          <SectionLabel>How it works</SectionLabel>
          <SectionHeading>Three steps to get started.</SectionHeading>
          <SectionSubtitle>
            Set up in minutes. Works automatically from there.
          </SectionSubtitle>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-6 text-left">
            {feature.howItWorks.map((step) => (
              <div key={step.number} className="flex flex-col gap-2">
                <span className="title-section text-ink-ghost">
                  {step.number}
                </span>
                <h3 className="text-[17px] font-medium text-ink-strong">
                  {step.title}
                </h3>
                <p className="text-[15px] leading-relaxed text-ink-muted">
                  {step.description}
                </p>
              </div>
            ))}
          </div>
        </m.section>
      )}

      {/* Use Cases */}
      {feature.useCases && (
        <m.section
          initial={{ opacity: 0, y: 24 }}
          whileInView={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.5 }}
          viewport={{ once: true }}
          className="max-w-6xl mx-auto px-6 py-20 text-center"
        >
          <SectionLabel>Use cases</SectionLabel>
          <SectionHeading>How teams use this.</SectionHeading>
          <SectionSubtitle>Real workflows, real outcomes.</SectionSubtitle>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-4 text-left">
            {feature.useCases.map((uc) => (
              <div
                key={uc.title}
                className={surfaceVariants({
                  size: "lg",
                  className: "rounded-[2rem]",
                })}
              >
                <h3 className="text-[17px] font-medium text-ink-strong mb-2">
                  {uc.title}
                </h3>
                <p className="text-[15px] leading-relaxed text-ink-muted">
                  {uc.description}
                </p>
              </div>
            ))}
          </div>
        </m.section>
      )}

      {/* FAQ */}
      {feature.faqs && (
        <m.section
          initial={{ opacity: 0, y: 24 }}
          whileInView={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.5 }}
          viewport={{ once: true }}
          className="max-w-3xl mx-auto px-6 py-20 text-center"
        >
          <SectionLabel>FAQ</SectionLabel>
          <SectionHeading>Frequently asked questions.</SectionHeading>
          <SectionSubtitle>Everything you need to know.</SectionSubtitle>
          <div className="text-left">
            <FAQAccordion faqs={[...feature.faqs]} />
          </div>
        </m.section>
      )}

      {/* Related Features */}
      {feature.relatedSlugs && (
        <m.section
          initial={{ opacity: 0, y: 24 }}
          whileInView={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.5 }}
          viewport={{ once: true }}
          className="max-w-6xl mx-auto px-6 py-20 text-center"
        >
          <SectionLabel>Related</SectionLabel>
          <SectionHeading>Features that work well together.</SectionHeading>
          <SectionSubtitle>
            Combine these with {feature.title} for more power.
          </SectionSubtitle>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-4 text-left">
            {feature.relatedSlugs.map((slug) => {
              const related = getFeatureBySlug(slug);
              if (!related) return null;
              const relatedColor = CATEGORY_COLORS[related.category];
              return (
                <Link
                  key={slug}
                  href={`/features/${slug}`}
                  className={surfaceVariants({
                    size: "lg",
                    className: "hover:bg-card-hover transition-colors",
                  })}
                >
                  <div
                    className={`mb-5 flex size-11 items-center justify-center rounded-2xl ${relatedColor.bg}`}
                  >
                    <FeatureIcon
                      name={related.icon}
                      className={relatedColor.icon}
                    />
                  </div>
                  <h3 className="text-sm font-medium text-ink mb-1">
                    {related.title}
                  </h3>
                  <p className="text-xs font-light text-ink-faint leading-relaxed">
                    {related.tagline}
                  </p>
                </Link>
              );
            })}
          </div>
        </m.section>
      )}

      <FinalSection />
    </div>
  );
}
