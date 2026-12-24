"use client";

import { CircleArrowLeft02Icon } from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import * as m from "motion/react-m";
import Image from "next/image";
import Link from "next/link";
import FAQAccordion from "@/components/seo/FAQAccordion";
import { GlowBackdrop } from "@/components/ui/GlowBackdrop";
import FinalSection from "@/features/landing/components/sections/FinalSection";
import GetStartedButton from "@/features/landing/components/shared/GetStartedButton";
import {
  CATEGORY_COLORS,
  type FeatureData,
  getFeatureBySlug,
} from "@/features/landing/data/featuresData";
import { getImageDimensions } from "@/lib/imageDimensions";
import { FeatureDemoWrapper } from "./FeatureDemoWrapper";
import { FeatureIcon } from "./FeatureIcon";

interface Props {
  feature: FeatureData;
}

const HERO_WALLPAPER = getImageDimensions(
  "/images/wallpapers/bands_gradient_1.webp",
);

const ease = [0.22, 1, 0.36, 1] as const;

function SectionLabel({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <p className="mb-4 text-xs font-medium uppercase tracking-widest text-accent">
      {children}
    </p>
  );
}

function SectionHeading({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <h2 className="font-serif mb-4 text-4xl font-normal text-ink-strong md:text-5xl">
      {children}
    </h2>
  );
}

function SectionSubtitle({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  return (
    <p className="mb-12 text-base font-light leading-relaxed text-ink-muted">
      {children}
    </p>
  );
}

export function FeatureDetailClient({ feature }: Readonly<Props>) {
  const categoryColor = CATEGORY_COLORS[feature.category];

  return (
    <div className="w-full min-h-screen">
      {/* Hero — full-width gradient band */}
      <div className="relative overflow-hidden pt-24">
        <GlowBackdrop glow="bands">
          <Image
            src="/images/wallpapers/bands_gradient_1.webp"
            alt=""
            width={HERO_WALLPAPER.width}
            height={HERO_WALLPAPER.height}
            sizes="100vw"
            className="pointer-events-none absolute inset-0 h-full w-full object-cover select-none"
            priority
          />
        </GlowBackdrop>
        {/* Fade into page bg at the bottom */}
        <div className="pointer-events-none absolute bottom-0 inset-x-0 hidden h-40 bg-gradient-to-b dark:block from-transparent to-background" />

        {/* Back link */}
        <div className="relative z-10 px-6">
          <Link
            href="/features"
            className="flex items-center gap-1 py-1 text-xs text-ink-body transition-colors hover:text-ink-strong"
          >
            <CircleArrowLeft02Icon width={16} height={16} /> All features
          </Link>
        </div>

        {/* Hero text */}
        <section className="relative z-10 py-12 max-w-3xl mx-auto px-6 text-center">
          <m.div
            initial={{ opacity: 0, y: 12 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.5, ease }}
            className={`text-xs uppercase tracking-widest mb-4 font-medium ${categoryColor.icon}`}
          >
            {feature.category}
          </m.div>
          <m.h1
            initial={{ opacity: 0, y: 24 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.7, ease, delay: 0.1 }}
            className="font-serif text-5xl md:text-6xl lg:text-7xl font-normal text-ink-strong mb-6 leading-display"
          >
            {feature.headline}
          </m.h1>
          <m.p
            initial={{ opacity: 0, y: 24 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.7, ease, delay: 0.2 }}
            className="text-lg md:text-xl font-light leading-relaxed text-ink-strong max-w-2xl mx-auto mb-10"
          >
            {feature.subheadline}
          </m.p>
          <m.div
            initial={{ opacity: 0, y: 16 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.7, ease, delay: 0.3 }}
          >
            <GetStartedButton text="Get started" tone="void" size="large" />
          </m.div>
        </section>

        {/* Demo — inside the hero gradient */}
        <m.div
          initial={{ opacity: 0, y: 24 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.6, ease, delay: 0.4 }}
          className="relative z-10 max-w-4xl mx-auto px-6 pb-20"
        >
          <div className={surfaceVariants()}>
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
              className={surfaceVariants({ size: "lg" })}
            >
              <div
                className={`rounded-xl p-2 w-9 h-9 mb-4 flex items-center justify-center ${categoryColor.bg}`}
              >
                <FeatureIcon
                  name={benefit.icon}
                  className={categoryColor.icon}
                />
              </div>
              <h3 className="text-sm font-medium text-ink mb-2">
                {benefit.title}
              </h3>
              <p className="text-sm font-light text-ink-muted leading-relaxed">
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
                <span className="text-4xl font-mono text-ink-ghost">
                  {step.number}
                </span>
                <h3 className="text-sm font-medium text-ink">{step.title}</h3>
                <p className="text-sm font-light text-ink-muted">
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
              <div key={uc.title} className={surfaceVariants({ size: "lg" })}>
                <h3 className="text-sm font-medium text-ink mb-2">
                  {uc.title}
                </h3>
                <p className="text-sm font-light text-ink-muted leading-relaxed">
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
                    className={`rounded-xl p-2 w-9 h-9 mb-4 flex items-center justify-center ${relatedColor.bg}`}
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
