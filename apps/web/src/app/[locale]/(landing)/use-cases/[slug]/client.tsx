"use client";

import type { TaskTemplateResponse } from "@shared/api/generated";
import { surfaceVariants } from "@shared/cards/surface";
import type { ReactNode } from "react";
import { getToolCategoryIcon } from "@/features/chat/utils/toolIcons";
import FinalSection from "@/features/landing/components/sections/FinalSection";
import { DEFAULT_TASK_ICON_COLOR } from "@/features/tasks/icons/taskIconStyle";
import { onEvent, onSchedule } from "@/features/tasks/model/whenModel";
import MetaInfoCard from "@/features/use-cases/components/MetaInfoCard";
import { AuthorPicture } from "@/features/use-cases/components/TemplateAuthorLine";
import ToolsList from "@/features/use-cases/components/ToolsList";
import UseCaseDetailLayout from "@/features/use-cases/components/UseCaseDetailLayout";
import { FEATURED_USE_CASE_CATEGORY } from "@/features/use-cases/constants";
import { useCopyTemplate } from "@/features/use-cases/hooks/useCopyTemplate";
import { authorOf } from "@/features/use-cases/utils/templateAuthor";

interface UseCaseDetailClientProps {
  template: TaskTemplateResponse;
  relatedUseCases: readonly TaskTemplateResponse[];
  /** The template's catalog icon in its color, rendered by the server page. */
  heroIconElement?: ReactNode;
}

const TRIGGER_ICON = { size: 20, width: 20, height: 20 };

/** What starts it, in a few words, with the app whose event it is. */
function whenOf({ trigger }: TaskTemplateResponse) {
  if (trigger?.cron) return onSchedule(trigger.cron);
  if (trigger?.trigger_name) return onEvent(trigger.trigger_name);
  return undefined;
}

export default function UseCaseDetailClient({
  template,
  relatedUseCases,
  heroIconElement,
}: Readonly<UseCaseDetailClientProps>) {
  const { isCopying, copy } = useCopyTemplate();
  const { slug, body, apps, categories, icon_color } = template;
  const author = authorOf(template);
  const when = whenOf(template);
  const topic = categories.find(
    (category) => category !== FEATURED_USE_CASE_CATEGORY,
  );

  return (
    <div className="relative">
      <UseCaseDetailLayout
        breadcrumbs={[
          { label: "Home", href: "/" },
          { label: "Use Cases", href: "/use-cases" },
          { label: topic ?? (template.is_featured ? "Featured" : "Community") },
        ]}
        template={template}
        icon={
          heroIconElement && (
            <div
              className="flex size-12 shrink-0 items-center justify-center rounded-xl bg-picked-soft"
              style={{ "--picked": icon_color ?? DEFAULT_TASK_ICON_COLOR }}
            >
              {heroIconElement}
            </div>
          )
        }
        isCreating={isCopying}
        onCreate={() => void copy(slug)}
        metaInfo={
          <>
            <MetaInfoCard
              icon={<AuthorPicture author={author} loading="eager" />}
              label="Created by"
              value={author.name}
            />
            {apps.length > 0 && (
              <ToolsList
                tools={apps.map(({ id, name }) => ({ name, category: id }))}
              />
            )}
            {when && (
              <MetaInfoCard
                icon={
                  when.app
                    ? getToolCategoryIcon(when.app, {
                        ...TRIGGER_ICON,
                        showBackground: false,
                        loading: "eager",
                      })
                    : undefined
                }
                label="Runs"
                value={when.label}
              />
            )}
          </>
        }
        detailedContent={
          <div
            className={surfaceVariants({
              tone: "panel",
              size: "lg",
              className: "rounded-4xl h-full",
            })}
          >
            <h2 className="mb-2 text-sm font-medium text-ink-faint">
              What GAIA does
            </h2>
            <p className="whitespace-pre-wrap text-ink-body">{body}</p>
          </div>
        }
        relatedUseCases={relatedUseCases}
      />
      <FinalSection />
    </div>
  );
}
