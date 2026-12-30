"use client";

import type { URLResponse } from "@shared/api/generated";
import Link from "next/link";
import { useEffect } from "react";
import { PageGaia } from "@/components/shared/PageGaia";

import { type ToolCategory, toolCategories, tools } from "@/data/tools";
import ToolCard from "@/features/thanks/components/ToolCard";
import { track } from "@/lib/analytics";

interface ThanksProps {
  toolsMetadata: Record<string, URLResponse>;
}

export default function Thanks({ toolsMetadata }: Readonly<ThanksProps>) {
  useEffect(() => {
    track("thanks:page_viewed", {});
  }, []);

  const toolsByCategory = toolCategories.reduce(
    (acc, category) => {
      acc[category] = tools.filter((tool) => tool.category === category);
      return acc;
    },
    {} as Record<ToolCategory, typeof tools>,
  );

  return (
    <div className="flex min-h-screen w-screen justify-center px-6 py-28">
      <div className="relative w-full max-w-6xl space-y-16">
        <div className="space-y-6 text-center">
          <PageGaia pose="love" />

          <div className="space-y-4">
            <h1 className="title-page">Tools We Love</h1>
            <p className="mx-auto max-w-2xl text-lg leading-relaxed text-ink-muted">
              GAIA is built on the shoulders of giants. This page exists to
              celebrate open-source culture and the incredible tools that make
              building great software possible. These projects inspire us daily,
              and we want to raise awareness for just how amazing they are.
            </p>
          </div>
        </div>

        <div className="space-y-16">
          {toolCategories.map((category, index) => {
            const categoryTools = toolsByCategory[category];
            if (!categoryTools || categoryTools.length === 0) return null;

            return (
              <section key={category} className="space-y-7">
                <h2 className="title-section text-center">
                  {category}{" "}
                  <span className="align-middle font-sans text-base font-normal tracking-normal text-ink-faint tabular-nums">
                    {categoryTools.length}
                  </span>
                </h2>

                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-4">
                  {categoryTools.map((tool) => (
                    <ToolCard
                      key={tool.name}
                      tool={tool}
                      metadata={toolsMetadata[tool.url]}
                      eager={index === 0}
                    />
                  ))}
                </div>
              </section>
            );
          })}
        </div>

        <div className="border-t border-line pt-12 text-center">
          <p className="text-sm text-ink-muted">
            Thank you to all the maintainers, contributors, and communities
            behind these amazing projects.{" "}
            <Link href="/about" className="underline underline-offset-2">
              Why we build GAIA in the open
            </Link>
          </p>
        </div>
      </div>
    </div>
  );
}
