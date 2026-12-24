import type { TaskTemplateResponse } from "@shared/api/generated";
import type { ReactNode } from "react";
import {
  PageBreadcrumbs,
  type PageCrumb,
} from "@/components/seo/PageBreadcrumbs";

import { RaisedButton } from "@/components/ui/raised-button";
import { track } from "@/lib/analytics";

import PublishWorkflowCTA from "./PublishWorkflowCTA";
import ShareButton from "./ShareButton";
import { YouMightAlsoLike } from "./YouMightAlsoLike";

interface UseCaseDetailLayoutProps {
  breadcrumbs: readonly PageCrumb[];
  template: TaskTemplateResponse;
  /** The template's own icon, beside the title. */
  icon?: ReactNode;
  isCreating: boolean;
  onCreate: () => void;
  metaInfo: ReactNode;
  detailedContent?: ReactNode;
  relatedUseCases: readonly TaskTemplateResponse[];
}

export default function UseCaseDetailLayout({
  breadcrumbs,
  template,
  icon,
  isCreating,
  onCreate,
  metaInfo,
  detailedContent,
  relatedUseCases,
}: Readonly<UseCaseDetailLayoutProps>) {
  const { title, summary, slug } = template;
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
              <h1 className="text-5xl font-normal text-foreground">{title}</h1>
            </div>
            <p className="text-lg leading-relaxed text-zinc-500 max-w-5xl mt-6">
              {summary}
            </p>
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
                onCreate();
              }}
              disabled={isCreating}
            >
              {isCreating ? "Creating..." : "Add to your GAIA"}
            </RaisedButton>
          </div>
        </div>

        <div className="flex min-h-[40vh] flex-col gap-8">
          <div className="flex flex-wrap items-start gap-2">{metaInfo}</div>

          {detailedContent}
        </div>

        <YouMightAlsoLike templates={relatedUseCases} />

        <PublishWorkflowCTA />
      </div>
    </div>
  );
}
