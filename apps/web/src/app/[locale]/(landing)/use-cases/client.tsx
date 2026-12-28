"use client";

import { useRef } from "react";
import { EmptyState } from "@/components/shared/EmptyState";
import { PageGaia } from "@/components/shared/PageGaia";

import FinalSection from "@/features/landing/components/sections/FinalSection";
import PublishWorkflowCTA from "@/features/use-cases/components/PublishWorkflowCTA";
import UseCaseSection from "@/features/use-cases/components/UseCaseSection";
import type { CommunityWorkflow } from "@/features/workflows/api/workflowApi";
import UnifiedWorkflowCard from "@/features/workflows/components/shared/UnifiedWorkflowCard";

// The community grid's first row (lg:grid-cols-3): the server renders it in the first viewport.
const COMMUNITY_FIRST_ROW = 3;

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
          <PageGaia pose="list" />
          <h1 className="title-page mb-1">See what's Possible</h1>
          <p className="mx-auto max-w-3xl text-lg text-ink-body">
            Practical use cases showing how GAIA works for you
          </p>
        </div>
        <UseCaseSection
          dummySectionRef={contentRef}
          columns={3}
          options={{ useBlurEffect: true, opensInView: true }}
        />
        <div id="community-section" className="mt-22 space-y-6">
          <div className="mb-14 text-center">
            <h2 className="title-section mb-1">Published by The Community</h2>
            <p className="mx-auto max-w-3xl text-lg text-ink-body">
              Discover what others are building with GAIA
            </p>
          </div>
          {communityWorkflows.length === 0 ? (
            <EmptyState
              pose="machine"
              title="Nothing from the community yet"
              description="Publish a workflow and yours is the first one here."
            />
          ) : (
            <div className="mx-auto grid max-w-7xl grid-cols-1 gap-6 sm:grid-cols-2 lg:grid-cols-3">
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
