import type { ReactNode } from "react";
import {
  PageBreadcrumbs,
  type PageCrumb,
} from "@/components/seo/PageBreadcrumbs";

import { RaisedButton } from "@/components/ui/raised-button";
import type {
  CommunityWorkflow,
  Workflow,
} from "@/features/workflows/api/workflowApi";
import { track } from "@/lib/analytics";
import type { UseCase } from "@/types/features/workflowTypes";

import PublishWorkflowCTA from "./PublishWorkflowCTA";
import ShareButton from "./ShareButton";
import { YouMightAlsoLike } from "./YouMightAlsoLike";

interface UseCaseDetailLayoutProps {
  breadcrumbs: readonly PageCrumb[];
  /** The curated use case or community workflow the page presents. */
  workflow: UseCase | Workflow;
  /** Optional workflow icon rendered beside the title */
  icon?: ReactNode;
  slug: string;
  isCreating: boolean;
  onCreateWorkflow: () => void;
  metaInfo: ReactNode;
  detailedContent?: ReactNode;
  steps?: ReactNode;
  relatedUseCases: readonly CommunityWorkflow[];
}

export default function UseCaseDetailLayout({
  breadcrumbs,
  workflow,
  icon,
  slug,
  isCreating,
  onCreateWorkflow,
  metaInfo,
  detailedContent,
  steps,
  relatedUseCases,
}: Readonly<UseCaseDetailLayoutProps>) {
  const description =
    ("detailed_description" in workflow && workflow.detailed_description) ||
    workflow.description;

  return (
    <div className="flex min-h-screen w-full justify-center overflow-y-auto pt-34 pb-20 relative z-[1]">
      {/* max-w-7xl + px matches FinalSection's container so the page content
          and the CTA below it share one edge. */}
      <div className="mx-auto w-full max-w-7xl space-y-5 px-4 sm:px-6">
        <PageBreadcrumbs className="mb-3" items={breadcrumbs} />

        <div className="flex w-full items-start justify-between gap-2">
          <div className="flex-1 space-y-2">
            <div className="flex items-center gap-4">
              {icon}
              <h1 className="text-5xl font-normal text-foreground">
                {workflow.title}
              </h1>
            </div>
            {description && (
              <p className="text-lg leading-relaxed text-zinc-500 max-w-5xl mt-6">
                {description}
              </p>
            )}
          </div>

          <div className="flex items-center gap-3">
            <ShareButton id={slug} />
            <RaisedButton
              color="#00bbff"
              className="shrink-0"
              onClick={() => {
                track("use_cases:clicked", {
                  use_case_id: slug,
                });
                onCreateWorkflow();
              }}
              disabled={isCreating}
            >
              {isCreating ? "Creating..." : "Add to your GAIA"}
            </RaisedButton>
          </div>
        </div>

        <div className="flex min-h-[40vh] flex-col gap-8">
          <div className="flex flex-wrap items-start gap-2">{metaInfo}</div>

          <div className="grid gap-8 lg:grid-cols-3">
            {detailedContent && (
              <div className="lg:col-span-2">{detailedContent}</div>
            )}
            {steps}
          </div>
        </div>

        <YouMightAlsoLike workflows={relatedUseCases} />

        <PublishWorkflowCTA />
      </div>
    </div>
  );
}
