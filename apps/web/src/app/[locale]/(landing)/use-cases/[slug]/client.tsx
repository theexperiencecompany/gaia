"use client";

import { ONE_CLICK_WORKFLOW_DELIVERY } from "@gaia/shared";
import { PlayIcon, UserCircle02Icon } from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import { getToolDisplayName } from "@shared/icons";
import { formatCompactNumber } from "@shared/utils";
import Image from "next/image";
import { type ReactNode, useTransition } from "react";
import { useAuth } from "@/features/auth/hooks/useAuth";
import { useWorkflowSelection } from "@/features/chat/hooks/useWorkflowSelection";
import { getToolCategoryIcon } from "@/features/chat/utils/toolIcons";
import { useIntegrationLookup } from "@/features/integrations/hooks/useIntegrationLookup";
import { useIntegrations } from "@/features/integrations/hooks/useIntegrations";
import FinalSection from "@/features/landing/components/sections/FinalSection";
import MetaInfoCard from "@/features/use-cases/components/MetaInfoCard";
import ToolsList from "@/features/use-cases/components/ToolsList";
import UseCaseDetailLayout from "@/features/use-cases/components/UseCaseDetailLayout";
import type {
  CommunityWorkflow,
  Workflow,
} from "@/features/workflows/api/workflowApi";
import WorkflowSteps from "@/features/workflows/components/shared/WorkflowSteps";
import { DEFAULT_WORKFLOW_ICON_COLOR } from "@/features/workflows/constants/workflowIconStyle";
import { useWorkflowCreation } from "@/features/workflows/hooks/useWorkflowCreation";
import { getTriggerDisplayInfo } from "@/features/workflows/triggers/utils";
import { resolveCreatorAvatar } from "@/features/workflows/utils/creator";
import type { UseCase } from "@/types/features/workflowTypes";

interface UseCaseDetailClientProps {
  useCase: UseCase | null;
  communityWorkflow: Workflow | null;
  slug: string;
  relatedUseCases: readonly CommunityWorkflow[];
  /** The workflow's catalog icon in its color, rendered by the server page. */
  heroIconElement?: ReactNode;
}

function buildWorkflowRequest(
  useCase: UseCase | null,
  communityWorkflow: Workflow | null,
) {
  const title = useCase?.title || communityWorkflow?.title;
  const description = useCase?.description || communityWorkflow?.description;
  const existingSteps = useCase?.steps || communityWorkflow?.steps;

  if (!title || !description) return null;

  // Convert PublicWorkflowStep to WorkflowStepData format if steps exist
  const formattedSteps = existingSteps?.map((step, index) => ({
    id: step.id || `step_${index}`,
    title: step.title,
    description: step.description,
    category: step.category,
  }));

  return {
    title,
    description,
    prompt: useCase?.prompt || communityWorkflow?.prompt || description,
    icon: useCase?.icon ?? communityWorkflow?.icon ?? undefined,
    icon_color:
      useCase?.icon_color ?? communityWorkflow?.icon_color ?? undefined,
    // Reproduce the advertised trigger; manual only as a fallback.
    trigger_config: useCase?.trigger_config ??
      communityWorkflow?.trigger_config ?? {
        type: "manual" as const,
        enabled: true,
      },
    system_workflow_key:
      useCase?.system_workflow_key ??
      communityWorkflow?.system_workflow_key ??
      undefined,
    copied_from: useCase?.published_id ?? communityWorkflow?.id,
    // Pass formatted steps if available to avoid regeneration
    ...(formattedSteps &&
      formattedSteps.length > 0 && {
        steps: formattedSteps,
      }),
    // Only generate if no steps exist
    generate_immediately: !formattedSteps || formattedSteps.length === 0,
    delivery: ONE_CLICK_WORKFLOW_DELIVERY,
  };
}

/** The workflow's chosen icon, on its own tinted tile, beside the page title. */
function renderHeroIcon(
  iconElement: ReactNode | undefined,
  iconColor: string | null | undefined,
) {
  if (!iconElement) return undefined;
  const color = iconColor ?? DEFAULT_WORKFLOW_ICON_COLOR;
  return (
    <div
      className="flex size-12 shrink-0 items-center justify-center rounded-xl bg-picked-soft"
      style={{ "--picked": color }}
    >
      {iconElement}
    </div>
  );
}

function deriveCreatorInfo(
  communityWorkflow: Workflow | null,
  useCase: UseCase | null,
) {
  if (!communityWorkflow && useCase?.creator) {
    return {
      creatorName: useCase.creator.name,
      creatorAvatar: resolveCreatorAvatar(useCase.creator),
      showCreator: true,
    };
  }

  // Explore cards carry a creator (the GAIA team by default) just like community
  // ones — without this the built-in and curated pages showed no author at all.

  const hasCreatorObject =
    communityWorkflow &&
    "creator" in communityWorkflow &&
    communityWorkflow.creator;
  let creatorName: string | undefined;
  if (hasCreatorObject) creatorName = communityWorkflow.creator?.name;
  else if (communityWorkflow?.created_by) creatorName = "Community Member";
  else if (communityWorkflow) creatorName = "GAIA Team";
  const creatorById = communityWorkflow?.created_by
    ? { id: communityWorkflow.created_by }
    : null;
  const creatorRecord = hasCreatorObject
    ? communityWorkflow.creator
    : creatorById;

  return {
    creatorName,
    creatorAvatar: resolveCreatorAvatar(creatorRecord),
    showCreator: !!creatorName,
  };
}

function deriveRunCountText(
  communityWorkflow: Workflow | null,
  useCase: UseCase | null,
) {
  const runCount = communityWorkflow
    ? communityWorkflow.total_executions || 0
    : (useCase?.total_executions ?? 0);
  if (runCount === 0) return "Never";
  return formatCompactNumber(runCount);
}

function deriveFormattedSteps(
  useCase: UseCase | null,
  communityWorkflow: Workflow | null,
) {
  if (!useCase) return communityWorkflow?.steps;
  return useCase.steps?.map((step, index) => ({
    id: `step-${index}`,
    title: step.title,
    description: step.description,
    category: useCase.integrations[index % useCase.integrations.length],
  }));
}

interface UseCaseMetaInfoProps {
  showCreator: boolean;
  creatorName?: string;
  creatorAvatar?: string;
  tools: Array<{ name: string; category: string }>;
  sourceIntegration?: string | null;
  integrationLabel?: string;
  runCountText: string;
  triggerInfo: { label: string; integrationId?: string } | null;
}

/** The chip row under the title: author, tools, provenance, runs, trigger. */
function UseCaseMetaInfo({
  showCreator,
  creatorName,
  creatorAvatar,
  tools,
  sourceIntegration,
  integrationLabel,
  runCountText,
  triggerInfo,
}: Readonly<UseCaseMetaInfoProps>) {
  return (
    <>
      {showCreator && (
        <MetaInfoCard
          icon={
            <div className="flex h-6 w-6 shrink-0 items-center justify-center overflow-hidden rounded-full">
              {creatorAvatar ? (
                <Image
                  src={creatorAvatar}
                  alt={creatorName ?? "Creator"}
                  width={100}
                  height={100}
                  className="object-contain"
                  loading="eager"
                />
              ) : (
                <UserCircle02Icon className="h-6 w-6 text-ink-body" />
              )}
            </div>
          }
          label="Created by"
          value={creatorName}
        />
      )}

      {tools.length > 0 && <ToolsList tools={tools} />}

      {sourceIntegration && (
        <MetaInfoCard
          icon={getToolCategoryIcon(sourceIntegration, {
            size: 28,
            width: 28,
            height: 28,
            showBackground: false,
            loading: "eager",
          })}
          label="Included with"
          value={integrationLabel}
        />
      )}

      <MetaInfoCard
        icon={<PlayIcon className="h-7 w-7 text-ink-muted" />}
        label="Total runs"
        value={runCountText}
      />

      {triggerInfo && (
        <MetaInfoCard
          icon={
            triggerInfo.integrationId
              ? getToolCategoryIcon(triggerInfo.integrationId, {
                  size: 20,
                  width: 20,
                  height: 20,
                  showBackground: false,
                  loading: "eager",
                })
              : undefined
          }
          label="Trigger"
          value={<span className="capitalize">{triggerInfo.label}</span>}
        />
      )}
    </>
  );
}

/** Creating the workflow behind a use case, gated on being signed in. */
function useCreateFromUseCase(
  useCase: UseCaseDetailClientProps["useCase"],
  communityWorkflow: UseCaseDetailClientProps["communityWorkflow"],
) {
  const [isCreating, startCreateTransition] = useTransition();
  const { createWorkflow } = useWorkflowCreation();
  const { selectWorkflow } = useWorkflowSelection();
  const { isAuthenticated, openLoginModal } = useAuth();

  const handleCreateWorkflow = () => {
    if (!isAuthenticated) {
      openLoginModal();
      return;
    }
    const workflowRequest = buildWorkflowRequest(useCase, communityWorkflow);
    if (!workflowRequest) return;

    startCreateTransition(async () => {
      try {
        const result = await createWorkflow(workflowRequest);
        if (result.success && result.workflow)
          selectWorkflow(result.workflow, { autoSend: false });
      } catch (error) {
        console.error("Workflow creation error:", error);
      }
    });
  };

  return { isCreating, handleCreateWorkflow };
}

/** Everything the detail layout shows, from whichever source the page resolved. */
function deriveDetail(
  useCase: UseCaseDetailClientProps["useCase"],
  communityWorkflow: UseCaseDetailClientProps["communityWorkflow"],
  slug: string,
  heroIconElement: ReactNode | undefined,
) {
  const data = useCase || communityWorkflow;
  if (!data) return null;
  const steps = useCase?.steps || communityWorkflow?.steps;
  // Dedupe by category so a workflow with multiple steps using the same tool
  // only renders one chip in the tools list.
  const tools = Array.from(
    new Map(
      (steps || []).map((step) => [
        step.category,
        { name: step.category, category: step.category },
      ]),
    ).values(),
  );
  return {
    workflow: data,
    workflowPrompt: useCase?.prompt || communityWorkflow?.prompt,
    sourceIntegration:
      useCase?.source_integration ?? communityWorkflow?.source_integration,
    heroIcon: renderHeroIcon(heroIconElement, data.icon_color),
    currentSlug: useCase?.slug ?? communityWorkflow?.slug ?? slug,
    breadcrumbs: [
      { label: "Home", href: "/" },
      { label: "Use Cases", href: "/use-cases" },
      {
        label: useCase
          ? useCase.categories.find((cat) => cat !== "featured") ||
            useCase.categories[0]
          : "Community",
      },
    ],
    creator: deriveCreatorInfo(communityWorkflow, useCase),
    tools,
    runCountText: deriveRunCountText(communityWorkflow, useCase),
    steps,
    stepsFormatted: deriveFormattedSteps(useCase, communityWorkflow),
  };
}

export default function UseCaseDetailClient({
  useCase,
  communityWorkflow,
  slug,
  relatedUseCases,
  heroIconElement,
}: Readonly<UseCaseDetailClientProps>) {
  const { isCreating, handleCreateWorkflow } = useCreateFromUseCase(
    useCase,
    communityWorkflow,
  );
  const { integrations } = useIntegrations();
  const { getIntegrationName } = useIntegrationLookup();

  const detail = deriveDetail(
    useCase,
    communityWorkflow,
    slug,
    heroIconElement,
  );
  if (!detail) return null;
  const {
    workflow,
    workflowPrompt,
    sourceIntegration,
    heroIcon,
    currentSlug,
    breadcrumbs,
    creator: { creatorName, creatorAvatar, showCreator },
    tools,
    runCountText,
    steps,
    stepsFormatted,
  } = detail;

  // Prepare trigger info (only for community workflows)
  const triggerInfo = communityWorkflow
    ? getTriggerDisplayInfo(communityWorkflow, integrations)
    : null;
  const shouldShowTrigger =
    communityWorkflow && communityWorkflow.trigger_config.type !== "manual";

  return (
    <div className="relative">
      <UseCaseDetailLayout
        breadcrumbs={breadcrumbs}
        workflow={workflow}
        icon={heroIcon}
        slug={currentSlug}
        isCreating={isCreating}
        onCreateWorkflow={handleCreateWorkflow}
        metaInfo={
          <UseCaseMetaInfo
            showCreator={showCreator}
            creatorName={creatorName}
            creatorAvatar={creatorAvatar}
            tools={tools}
            sourceIntegration={sourceIntegration}
            integrationLabel={
              sourceIntegration
                ? (getIntegrationName(sourceIntegration) ??
                  getToolDisplayName(sourceIntegration))
                : undefined
            }
            runCountText={runCountText}
            triggerInfo={shouldShowTrigger ? triggerInfo : null}
          />
        }
        detailedContent={
          workflowPrompt ? (
            <div
              className={surfaceVariants({
                tone: "panel",
                size: "lg",
                className: "rounded-4xl h-full",
              })}
            >
              <div className="mb-2 text-sm font-medium text-ink-faint">
                Prompt
              </div>
              <p className="whitespace-pre-wrap text-ink-body">
                {workflowPrompt}
              </p>
            </div>
          ) : undefined
        }
        steps={
          steps && steps.length > 0 ? (
            <div className="w-fit shrink-0">
              <div
                className={surfaceVariants({
                  tone: "panel",
                  size: "lg",
                  pad: "none",
                  className: "rounded-4xl sticky top-8 p-6 pb-2",
                })}
              >
                <h2 className="mb-2 text-sm font-medium text-ink-faint">
                  Steps
                </h2>
                <WorkflowSteps steps={stepsFormatted || []} size="large" />
              </div>
            </div>
          ) : undefined
        }
        relatedUseCases={relatedUseCases}
      />
      <FinalSection />
    </div>
  );
}
