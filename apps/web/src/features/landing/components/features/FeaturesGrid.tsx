"use client";

import { Description, InputGroup, Kbd, Label, TextField } from "@heroui/react";
import { ArrowRight02Icon, Search01Icon } from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import type { Easing, Variants } from "motion/react";
import * as m from "motion/react-m";
import Link from "next/link";
import { type ReactNode, useEffect, useRef, useState } from "react";
import { PageGaia } from "@/components/shared/PageGaia";
import LazyMotionProvider from "@/features/landing/components/LazyMotionProvider";
import FinalSection from "@/features/landing/components/sections/FinalSection";
import GetStartedButton from "@/features/landing/components/shared/GetStartedButton";
import {
  CATEGORY_COLORS,
  FEATURE_CATEGORIES,
  getFeaturesByCategory,
} from "@/features/landing/data/featuresData";
import { FeatureIcon } from "./FeatureIcon";

const ease = [0.22, 1, 0.36, 1] as const;
const EASE_OUT: Easing = "easeOut";

const containerVariants: Variants = {
  hidden: {},
  visible: { transition: { staggerChildren: 0.05 } },
};

const cardVariants: Variants = {
  hidden: { opacity: 0, y: 16 },
  visible: {
    opacity: 1,
    y: 0,
    transition: { duration: 0.4, ease: EASE_OUT },
  },
};

/** The searchable feature catalogue; children render after it, above the closing CTA. */
export function FeaturesGrid({ children }: Readonly<{ children?: ReactNode }>) {
  const [search, setSearch] = useState("");
  const query = search.toLowerCase().trim();
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    function handleKeyDown(e: KeyboardEvent) {
      if ((e.ctrlKey || e.metaKey) && e.key === "f") {
        e.preventDefault();
        inputRef.current?.focus();
      }
    }
    document.addEventListener("keydown", handleKeyDown);
    return () => document.removeEventListener("keydown", handleKeyDown);
  }, []);

  return (
    <LazyMotionProvider>
      {/* Hero */}
      <section className="flex flex-col items-center px-6 pt-36 pb-14 text-center">
        <PageGaia pose="browser" />

        <m.h1
          initial={{ opacity: 0, y: 24 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.7, ease, delay: 0.1 }}
          className="title-page mb-6 max-w-4xl"
        >
          Everything GAIA can do.
        </m.h1>

        <m.p
          initial={{ opacity: 0, y: 24 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.7, ease, delay: 0.2 }}
          className="mb-10 max-w-2xl text-balance text-xl leading-relaxed text-ink-muted"
        >
          Everything GAIA can do across AI intelligence, productivity,
          automation, integrations, and every platform you use.
        </m.p>

        <m.div
          initial={{ opacity: 0, y: 16 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.7, ease, delay: 0.3 }}
        >
          <GetStartedButton text="Get started" size="lg" />
        </m.div>
      </section>

      {/* Feature categories */}
      <div className="mx-auto max-w-6xl px-6 py-16">
        {/* Search */}
        <m.div
          initial={{ opacity: 0, y: 12 }}
          whileInView={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.4, ease }}
          viewport={{ once: true }}
          className="mb-10 flex justify-center"
        >
          <TextField value={search} onChange={setSearch} className="max-w-md">
            <Label className="sr-only">Search features</Label>
            <Description className="sr-only">
              Search features by name or category
            </Description>
            <InputGroup>
              <InputGroup.Prefix>
                <Search01Icon className="size-4 shrink-0" />
              </InputGroup.Prefix>
              <InputGroup.Input
                ref={inputRef}
                type="text"
                aria-label="Search features"
                placeholder="Search features..."
              />
              {!search && (
                <InputGroup.Suffix>
                  <Kbd className="text-xs">
                    <Kbd.Abbr keyValue="ctrl" />F
                  </Kbd>
                </InputGroup.Suffix>
              )}
            </InputGroup>
          </TextField>
        </m.div>

        {FEATURE_CATEGORIES.map((category) => {
          const allFeatures = getFeaturesByCategory(category);
          const features = query
            ? allFeatures.filter(
                (f) =>
                  f.title.toLowerCase().includes(query) ||
                  f.tagline.toLowerCase().includes(query),
              )
            : allFeatures;
          if (features.length === 0) return null;
          return (
            <section key={category} className="mb-16">
              <h2 className="title-part mt-14 mb-7">{category}</h2>
              <m.div
                className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-3"
                variants={containerVariants}
                initial="hidden"
                whileInView="visible"
                viewport={{ once: true, margin: "-50px" }}
              >
                {features.map((feature) => {
                  const color = CATEGORY_COLORS[category];
                  return (
                    <m.div
                      key={feature.slug}
                      variants={cardVariants}
                      className="h-full"
                    >
                      <Link
                        href={`/features/${feature.slug}`}
                        className={surfaceVariants({
                          tone: "panel",
                          className:
                            "flex h-full flex-col rounded-[2rem] p-6 transition-colors hover:bg-card-hover",
                        })}
                      >
                        <div className="flex items-center justify-between">
                          <div
                            className={`flex size-11 items-center justify-center rounded-2xl ${color.bg}`}
                          >
                            <FeatureIcon
                              name={feature.icon}
                              size={26}
                              className={color.icon}
                            />
                          </div>
                          <ArrowRight02Icon
                            size={16}
                            className="text-ink-faint"
                          />
                        </div>
                        <p className="mt-5 text-[17px] font-medium text-ink-strong">
                          {feature.title}
                        </p>
                        <p className="mt-1 text-[15px] leading-relaxed text-ink-muted">
                          {feature.tagline}
                        </p>
                      </Link>
                    </m.div>
                  );
                })}
              </m.div>
            </section>
          );
        })}
      </div>
      {children}
      <FinalSection />
    </LazyMotionProvider>
  );
}
