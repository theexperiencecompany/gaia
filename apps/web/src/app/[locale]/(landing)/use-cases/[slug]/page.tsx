import { getToolDisplayName } from "@shared/icons";
import { formatCompactNumber } from "@shared/utils";
import type { Metadata } from "next";
import { notFound, redirect } from "next/navigation";
import { cache } from "react";
import UseCaseDetailClient from "@/app/[locale]/(landing)/use-cases/[slug]/client";
import { EffectMarketingUseCaseDetailBranch } from "@/components/effect/EffectMarketingBranch";
import JsonLd from "@/components/seo/JsonLd";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import type { Workflow } from "@/features/workflows/api/workflowApi";
import {
  getAllCommunityWorkflowsServer,
  getExploreWorkflowsServer,
  getPublicWorkflowServer,
} from "@/features/workflows/lib/serverWorkflowsApi";
import { findCopiedTemplate } from "@/features/workflows/lib/templateCopies";
import { resolveCreatorAvatar } from "@/features/workflows/utils/creator";
import { getImageDimensions } from "@/lib/imageDimensions";
import { prerenderedMarketingParams } from "@/lib/selfhost";
import { generateBreadcrumbSchema, siteConfig } from "@/lib/seo";
import type { UseCase } from "@/types/features/workflowTypes";
import {
  generateUseCaseMetadata,
  generateUseCaseStructuredData,
} from "@/utils/seoUtils";

const getExploreWorkflowsCached = cache((limit: number) =>
  getExploreWorkflowsServer(limit),
);

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";
const BLUEPRINT = getImageDimensions("/images/wallpapers/blueprint.webp");
const DOCS_BASE_URL =
  process.env.NODE_ENV === "development"
    ? "http://localhost:3001"
    : "https://docs.heygaia.io";

interface PageProps {
  params: Promise<{ readonly slug: string }>;
  /** Next always passes it; the route tests call `generateMetadata` with params alone. */
  searchParams?: Promise<{ effect?: string }>;
}

export const revalidate = 3600; // Revalidate every hour

async function allStaticParams() {
  const [explore, community] = await Promise.all([
    getExploreWorkflowsServer(1000),
    getAllCommunityWorkflowsServer(),
  ]);
  return [...explore, ...community].flatMap((w) =>
    w.slug ? [{ slug: w.slug }] : [],
  );
}

export function generateStaticParams() {
  return prerenderedMarketingParams(allStaticParams);
}

export const dynamicParams = true;

export async function generateMetadata({
  params,
}: PageProps): Promise<Metadata> {
  const { slug } = await params;
  const { useCase, communityWorkflow } = await resolveUseCase(slug);
  if (!useCase && !communityWorkflow) return {};
  const display = displayFromResolved(useCase, communityWorkflow);
  const template = communityWorkflow
    ? findCopiedTemplate(
        communityWorkflow,
        await getExploreWorkflowsCached(200),
      )
    : undefined;
  return generateUseCaseMetadata(
    {
      title: display.title,
      description: display.description,
      detailed_description: display.description,
      slug: useCase?.slug ?? communityWorkflow?.slug ?? slug,
      action_type: "workflow",
      integrations: display.integrations,
      categories: display.categories,
      published_id: display.published_id,
      creator: display.creator,
      steps: display.steps,
      trigger_config: display.trigger_config,
    },
    template?.slug ?? undefined,
  );
}

interface ResolvedUseCase {
  useCase: UseCase | null;
  communityWorkflow: Workflow | null;
  redirectTo: string | null;
  missing: boolean;
}

/**
 * Resolve a use-case slug to either a curated explore use-case or a community
 * workflow. Redirect targets are returned (not thrown) so the caller can invoke
 * redirect() outside of try/catch — redirect() throws a NEXT_REDIRECT control
 * flow error, which a surrounding catch would otherwise swallow or convert.
 */
const resolveUseCase = cache(async (slug: string): Promise<ResolvedUseCase> => {
  const isLegacyId = (canonicalSlug?: string | null) =>
    slug.startsWith("wf_") && !!canonicalSlug && canonicalSlug !== slug;

  {
    const workflows = await getExploreWorkflowsCached(200);
    const found = workflows.find((w) => w.id === slug || w.slug === slug);
    if (found) {
      if (isLegacyId(found.slug)) {
        return {
          useCase: null,
          communityWorkflow: null,
          redirectTo: `/use-cases/${found.slug}`,
          missing: false,
        };
      }
      return {
        useCase: {
          title: found.title,
          description: found.description || "",
          action_type: "workflow",
          icon: found.icon,
          icon_color: found.icon_color,
          system_workflow_key: found.system_workflow_key,
          source_integration: found.source_integration,
          trigger_config: found.trigger_config,
          prompt: found.prompt,
          integrations: found.steps?.map((s) => s.category) || [],
          categories: found.categories || ["featured"],
          published_id: found.id,
          slug: found.slug,
          steps: found.steps,
          creator: found.creator,
          total_executions: found.total_executions,
        } as UseCase,
        communityWorkflow: null,
        redirectTo: null,
        missing: false,
      };
    }
  }

  const workflow = await getPublicWorkflowServer(slug);
  // No workflow, or one without a canonical slug, has no valid use-case URL.
  if (!workflow?.slug) {
    return {
      useCase: null,
      communityWorkflow: null,
      redirectTo: null,
      missing: true,
    };
  }
  if (isLegacyId(workflow.slug)) {
    return {
      useCase: null,
      communityWorkflow: null,
      redirectTo: `/use-cases/${workflow.slug}`,
      missing: false,
    };
  }
  return {
    useCase: null,
    communityWorkflow: workflow,
    redirectTo: null,
    missing: false,
  };
});

type Resolved = Awaited<ReturnType<typeof resolveUseCase>>;

/** The page's SEO facts, from whichever source resolved. */
function displayFromResolved(
  useCase: Resolved["useCase"],
  communityWorkflow: Resolved["communityWorkflow"],
) {
  return {
    title: useCase?.title ?? communityWorkflow?.title ?? "",
    description: useCase?.description ?? communityWorkflow?.description ?? "",
    action_type: "workflow" as const,
    integrations:
      useCase?.integrations ??
      communityWorkflow?.steps?.map((s) => s.category) ??
      [],
    categories: useCase?.categories ?? ["featured"],
    published_id: useCase?.published_id ?? communityWorkflow?.id ?? "",
    creator: (useCase?.creator ?? communityWorkflow?.creator) || undefined,
    steps: useCase?.steps ?? communityWorkflow?.steps,
    trigger_config:
      useCase?.trigger_config ?? communityWorkflow?.trigger_config,
  };
}

/**
 * The detail layout's props: the same facts `deriveDetail` in client.tsx
 * computes, resolved where the route already holds both source objects.
 */
function effectDetailContent(
  useCase: UseCase | null,
  communityWorkflow: Workflow | null,
  slug: string,
) {
  const data = useCase ?? communityWorkflow;
  if (!data) return null;

  const rawSteps = useCase?.steps ?? communityWorkflow?.steps ?? [];
  const integrations = useCase?.integrations ?? [];
  const steps = useCase
    ? rawSteps.map((step, index) => ({
        id: `step-${index}`,
        title: step.title,
        description: step.description,
        category: integrations[index % (integrations.length || 1)] ?? "general",
      }))
    : rawSteps.map((step, index) => ({
        id: step.id ?? `step_${index}`,
        title: step.title,
        description: step.description,
        category: step.category,
      }));

  const tools = [
    ...new Map(
      rawSteps.map((step) => [step.category, { category: step.category }]),
    ).values(),
  ];

  const creator = (() => {
    if (useCase?.creator && !communityWorkflow) {
      return {
        name: useCase.creator.name,
        avatar: resolveCreatorAvatar(useCase.creator) ?? null,
      };
    }
    const hasCreatorObject = communityWorkflow?.creator;
    const name = hasCreatorObject
      ? communityWorkflow?.creator?.name
      : communityWorkflow?.created_by
        ? "Community Member"
        : communityWorkflow
          ? "GAIA Team"
          : undefined;
    if (!name) return null;
    return {
      name,
      avatar:
        resolveCreatorAvatar(
          hasCreatorObject
            ? communityWorkflow?.creator
            : communityWorkflow?.created_by
              ? { id: communityWorkflow.created_by }
              : null,
        ) ?? null,
    };
  })();

  const runCount = communityWorkflow
    ? communityWorkflow.total_executions || 0
    : (useCase?.total_executions ?? 0);
  const sourceIntegration =
    useCase?.source_integration ??
    communityWorkflow?.source_integration ??
    null;
  const currentSlug = useCase?.slug ?? communityWorkflow?.slug ?? slug;
  const triggerConfig = communityWorkflow?.trigger_config ?? null;

  return {
    title: data.title,
    description:
      useCase?.detailed_description ||
      useCase?.description ||
      communityWorkflow?.description ||
      null,
    prompt: useCase?.prompt || communityWorkflow?.prompt || null,
    icon: data.icon ?? null,
    iconColor: data.icon_color ?? null,
    slug: currentSlug,
    shareUrl: `${siteConfig.url}/use-cases/${currentSlug}`,
    breadcrumbs: [
      { label: "Home", href: "/" },
      { label: "Use Cases", href: "/use-cases" },
      {
        label: useCase
          ? useCase.categories.find((category) => category !== "featured") ||
            useCase.categories[0]
          : "Community",
        href: null,
      },
    ],
    creator,
    tools,
    sourceIntegration: sourceIntegration
      ? { id: sourceIntegration, label: getToolDisplayName(sourceIntegration) }
      : null,
    runCount: runCount === 0 ? "Never" : formatCompactNumber(runCount),
    trigger:
      triggerConfig && triggerConfig.type !== "manual"
        ? {
            type: triggerConfig.type,
            triggerName: triggerConfig.trigger_name ?? null,
            cronExpression: triggerConfig.cron_expression ?? null,
          }
        : null,
    steps,
    categories: useCase?.categories ?? [],
    cta: {
      title: "Publish Your Own Workflow",
      description:
        "Build and share your automation ideas with the GAIA community",
      linkLabel: "Learn How",
      href: `${DOCS_BASE_URL}/guides/marketplace`,
      imageSrc: "/images/wallpapers/blueprint.webp",
      imageWidth: BLUEPRINT.width,
      imageHeight: BLUEPRINT.height,
    },
  };
}

export default async function UseCaseDetailPage({
  params,
  searchParams,
}: PageProps) {
  const { slug } = await params;
  const effect = (await searchParams)?.effect;

  const { useCase, communityWorkflow, redirectTo, missing } =
    await resolveUseCase(slug);

  if (redirectTo) {
    redirect(redirectTo);
  }

  if (missing) {
    notFound();
  }

  const data = useCase || communityWorkflow;
  if (!data) {
    notFound();
  }

  const display = displayFromResolved(useCase, communityWorkflow);
  const structuredData = generateUseCaseStructuredData({ ...display, slug });

  const breadcrumbSchema = generateBreadcrumbSchema([
    { name: "Home", url: siteConfig.url },
    { name: "Use Cases", url: `${siteConfig.url}/use-cases` },
    {
      name: display.title,
      url: `${siteConfig.url}/use-cases/${slug}`,
    },
  ]);

  if (effect === "1" && EFFECT_UI_ENABLED) {
    const content = effectDetailContent(useCase, communityWorkflow, slug);
    if (content) {
      return (
        <>
          <JsonLd data={[structuredData, breadcrumbSchema]} />
          <EffectMarketingUseCaseDetailBranch
            apiBaseUrl={API_BASE_URL}
            content={content}
          />
        </>
      );
    }
  }

  return (
    <>
      <JsonLd data={[structuredData, breadcrumbSchema]} />
      <UseCaseDetailClient
        useCase={useCase}
        communityWorkflow={communityWorkflow}
        slug={slug}
      />
    </>
  );
}
