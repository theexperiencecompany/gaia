"use client";

import { Skeleton } from "@heroui/react";
import { CircleArrowUpRightIcon } from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import type { TaskTemplateResponse } from "@shared/api/generated";
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import {
  templateKeys,
  templatesApi,
} from "@/features/use-cases/api/templatesApi";
import TemplateCard from "@/features/use-cases/components/TemplateCard";

// Distinct keys for the sidebar loading placeholders (also serve as React keys).
const WORKFLOW_SKELETON_KEYS = ["wf-a", "wf-b", "wf-c"];

interface IntegrationTemplatesProps {
  /** The integration's own id */
  readonly integrationId: string;
  /** Max number to fetch */
  readonly limit?: number;
  /**
   * Visual variant.
   * - "sidebar" (default): compact heading, no card wrapper. For use in side panels.
   * - "section": full marketplace section styling (rounded-3xl card, large heading).
   */
  readonly variant?: "sidebar" | "section";
  /** Server-fetched templates; when present no client fetch runs. */
  readonly initialTemplates?: TaskTemplateResponse[];
}

const VIEW_MORE_HREF = "/use-cases";

function ViewMoreCard({ fullWidth = false }: { readonly fullWidth?: boolean }) {
  return (
    <Link
      href={VIEW_MORE_HREF}
      aria-label="View more tasks"
      className={`group flex ${fullWidth ? "min-h-45 w-full" : "w-72 shrink-0"} flex-col items-center justify-center gap-2 rounded-3xl border-3 border-dashed border-line-strong bg-transparent text-ink-muted transition-colors hover:border-transparent hover:bg-tint hover:text-ink`}
    >
      <CircleArrowUpRightIcon
        width={28}
        height={28}
        className="transition-transform group-hover:-translate-y-0.5 group-hover:translate-x-0.5"
      />
      <span className="text-sm font-medium">View more</span>
    </Link>
  );
}

export function IntegrationTemplates({
  integrationId,
  limit = 4,
  variant = "sidebar",
  initialTemplates,
}: Readonly<IntegrationTemplatesProps>) {
  const { data, isLoading } = useQuery({
    queryKey: templateKeys.forIntegration(integrationId),
    queryFn: () => templatesApi.forIntegration(integrationId, limit),
    staleTime: 5 * 60 * 1000,
    enabled: !initialTemplates,
  });

  // While loading, the sidebar shows a skeleton matching the cards so
  // it doesn't flash in; the "section" variant (a full marketplace block, not a
  // panel) stays null until resolved, and collapses to null again if empty.
  if (!initialTemplates && isLoading) {
    if (variant !== "sidebar") return null;
    return (
      <div className="flex flex-col gap-2 mt-6">
        <h2 className="text-sm font-medium text-ink-body">
          Workflows that use this integration
        </h2>
        <section
          aria-label="Loading tasks that use this integration"
          className="flex gap-3 overflow-x-auto pb-1 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
        >
          {WORKFLOW_SKELETON_KEYS.map((key) => (
            <Skeleton key={key} className="h-40 w-70 shrink-0 rounded-3xl" />
          ))}
        </section>
      </div>
    );
  }

  const templates = (initialTemplates ?? data?.templates ?? []).slice(0, limit);
  if (templates.length === 0) return null;

  if (variant === "section") {
    return (
      <section
        className={surfaceVariants({
          tone: "panel",
          size: "lg",
          className: "space-y-6",
        })}
      >
        <div>
          <h2 className="text-2xl font-medium text-foreground mb-2">
            Workflows that use this integration
          </h2>
          <p className="text-ink-muted text-sm leading-relaxed">
            Featured and community workflows that automate this integration with
            GAIA. Clone any of them in one click.
          </p>
        </div>
        <div className="grid grid-cols-1 gap-6 sm:grid-cols-2 lg:grid-cols-3">
          {templates.map((template) => (
            <TemplateCard key={template.id} template={template} />
          ))}
          <ViewMoreCard fullWidth />
        </div>
      </section>
    );
  }

  return (
    <div className="flex flex-col gap-2 mt-6">
      <h2 className="text-sm font-medium text-ink-body">
        Workflows that use this integration
      </h2>
      <section
        aria-label="Tasks that use this integration"
        className="flex gap-3 overflow-x-auto pb-1 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
      >
        {templates.map((template) => (
          <div key={template.id} className="w-70 shrink-0">
            <TemplateCard template={template} />
          </div>
        ))}
        <ViewMoreCard />
      </section>
    </div>
  );
}
