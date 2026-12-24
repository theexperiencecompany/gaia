"use client";

import type { TaskTemplateResponse } from "@shared/api/generated";
import { useRef } from "react";

import FinalSection from "@/features/landing/components/sections/FinalSection";
import PublishWorkflowCTA from "@/features/use-cases/components/PublishWorkflowCTA";
import TemplateCard from "@/features/use-cases/components/TemplateCard";
import UseCaseSection from "@/features/use-cases/components/UseCaseSection";

// The community grid's first row (lg:grid-cols-4): the server renders it in the first viewport.
const COMMUNITY_FIRST_ROW = 4;

interface UseCasesPageClientProps {
  /** What people published, without copies of GAIA's own. */
  community: TaskTemplateResponse[];
}

export default function UseCasesPageClient({
  community,
}: Readonly<UseCasesPageClientProps>) {
  const contentRef = useRef(null);

  return (
    <>
      <div className="relative z-1 container mx-auto pb-8 px-4 sm:px-6">
        <div className="mb-8 text-center">
          <h1 className="mb-1 font-serif text-4xl sm:text-6xl md:text-8xl font-normal">
            See what's Possible
          </h1>
          <p className="mx-auto max-w-3xl text-lg text-zinc-300/80">
            Practical use cases showing how GAIA works for you
          </p>
        </div>
        <UseCaseSection
          dummySectionRef={contentRef}
          options={{ useBlurEffect: true, opensInView: true }}
        />
        <div id="community-section" className="mt-22 space-y-6">
          <div className="mb-14 text-center">
            <h2 className="mb-1 font-serif text-3xl sm:text-5xl md:text-6xl font-normal">
              Published by The Community
            </h2>
            <p className="mx-auto max-w-3xl text-lg text-zinc-300/80">
              Discover what others are building with GAIA
            </p>
          </div>
          {community.length === 0 ? (
            <div className="flex h-48 items-center justify-center">
              <div className="text-zinc-400">
                No community workflows available yet
              </div>
            </div>
          ) : (
            <div className="mx-auto grid max-w-7xl grid-cols-1 gap-6 sm:grid-cols-2 lg:grid-cols-4 xl:grid-cols-4">
              {community.map((template, index) => (
                <TemplateCard
                  key={template.id}
                  template={template}
                  isBlurred
                  imageLoading={index < COMMUNITY_FIRST_ROW ? "eager" : "lazy"}
                />
              ))}
            </div>
          )}
        </div>
      </div>

      <PublishWorkflowCTA />
      <FinalSection />
    </>
  );
}
