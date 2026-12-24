"use client";

import { useRef } from "react";

import FinalSection from "@/features/landing/components/sections/FinalSection";
import PublishWorkflowCTA from "@/features/use-cases/components/PublishWorkflowCTA";
import UseCaseSection from "@/features/use-cases/components/UseCaseSection";
import type { CommunityWorkflow } from "@/features/workflows/api/workflowApi";
import UnifiedWorkflowCard from "@/features/workflows/components/shared/UnifiedWorkflowCard";

// The community grid's first row (lg:grid-cols-4): the server renders it in the first viewport.
const COMMUNITY_FIRST_ROW = 4;

interface UseCasesPageClientProps {
  communityWorkflows: CommunityWorkflow[];
}

export default function UseCasesPageClient({
  communityWorkflows,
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
          {communityWorkflows.length === 0 ? (
            <div className="flex h-48 items-center justify-center">
              <div className="text-zinc-400">
                No community workflows available yet
              </div>
            </div>
          ) : (
            <div className="mx-auto grid max-w-7xl grid-cols-1 gap-6 sm:grid-cols-2 lg:grid-cols-4 xl:grid-cols-4">
              {communityWorkflows.map((workflow, index) => (
                <UnifiedWorkflowCard
                  key={workflow.id}
                  communityWorkflow={workflow}
                  useBlurEffect={true}
                  variant="community"
                  showCreator={true}
                  imageLoading={index < COMMUNITY_FIRST_ROW ? "eager" : "lazy"}
                  href={
                    workflow.slug ? `/use-cases/${workflow.slug}` : undefined
                  }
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
