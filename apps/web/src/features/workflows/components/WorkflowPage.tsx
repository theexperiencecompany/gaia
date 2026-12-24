"use client";

import { useOverlayState } from "@heroui/react";
import { type IconProps, RedoIcon } from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import { useRouter, useSearchParams } from "next/navigation";
import React, {
  type ReactElement,
  type ReactNode,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import WorkflowsHeader from "@/components/layout/headers/WorkflowsHeader";
import { GaiaButton } from "@/components/shared/GaiaButton";
import UseCaseSection from "@/features/use-cases/components/UseCaseSection";
import { useWorkflows } from "@/features/workflows/hooks/useWorkflows";
import { useHeader } from "@/hooks/layout/useHeader";
import type { UseCase } from "@/types/features/workflowTypes";
import {
  type CommunityWorkflow,
  type Workflow,
  workflowApi,
} from "../api/workflowApi";
import { CommunityBanner } from "./CommunityBanner";
import CreateWorkflowModal from "./CreateWorkflowModal";
import EditWorkflowModal from "./EditWorkflowModal";
import UnifiedWorkflowCard from "./shared/UnifiedWorkflowCard";
import { WorkflowListSkeleton } from "./WorkflowSkeletons";

// Convert CommunityWorkflow to UseCase format
const convertToUseCase = (workflow: CommunityWorkflow): UseCase => {
  // Unique step categories in first-seen order, single pass.
  const integrations: string[] = [];
  const seenCategories = new Set<string>();
  for (const step of workflow.steps ?? []) {
    if (!seenCategories.has(step.category)) {
      seenCategories.add(step.category);
      integrations.push(step.category);
    }
  }

  return {
    title: workflow.title,
    description: workflow.description,
    action_type: "workflow",
    icon: workflow.icon,
    icon_color: workflow.icon_color,
    system_workflow_key: workflow.system_workflow_key,
    source_integration: workflow.source_integration,
    trigger_config: workflow.trigger_config ?? undefined,
    integrations,
    categories: workflow.categories || ["featured"],
    published_id: workflow.id,
    slug: workflow.slug,
    steps: workflow.steps,
    creator: workflow.creator,
  };
};

interface WorkflowGridProps<T> {
  items: T[];
  isLoading: boolean;
  error: string | null;
  empty: { title: string; description: string; action?: ReactNode };
  onRefetch: () => void;
  renderItem: (item: T) => ReactNode;
}

function renderGrid<T extends { id: string }>({
  items,
  isLoading,
  error,
  empty,
  onRefetch,
  renderItem,
}: WorkflowGridProps<T>) {
  if (isLoading) return <WorkflowListSkeleton />;

  if (error) {
    return (
      <div className="flex flex-col items-center justify-center space-y-4 py-1">
        <p className="text-ink-faint">{error}</p>
        <GaiaButton size="sm" variant="default-soft" onPress={onRefetch}>
          <RedoIcon className="h-4 w-4" />
          Try Again
        </GaiaButton>
      </div>
    );
  }

  if (items.length === 0) {
    return (
      <div
        className={surfaceVariants({
          tone: "panel",
          size: "lg",
          pad: "none",
          className:
            "flex flex-col items-center justify-center space-y-4 border-dashed border-2 border-line py-16",
        })}
      >
        <div className="text-center">
          <h3 className="text-lg font-medium text-ink-body">{empty.title}</h3>
          <p className="mt-2 text-sm text-ink-faint">{empty.description}</p>
        </div>
        {empty.action}
      </div>
    );
  }

  return (
    <div className="grid grid-cols-1 gap-6 @md:grid-cols-2 @3xl:grid-cols-3 @5xl:grid-cols-4">
      {items.map((item) => renderItem(item))}
    </div>
  );
}

function renderSection(
  title: string,
  description: string,
  children: ReactNode,
  icon?: ReactElement<IconProps>,
  count?: number,
) {
  return (
    <div className="mt-12 flex flex-col gap-3">
      <div className="flex flex-col space-y-1">
        <div className="flex items-center gap-2">
          {icon && <span> {React.cloneElement(icon)}</span>}
          <h2 className="text-2xl font-medium text-ink">{title}</h2>
          {count !== undefined && count > 0 && (
            <span className="rounded-full bg-card px-2.5 py-0.5 text-sm font-medium text-ink-muted">
              {count}
            </span>
          )}
        </div>
        <p className="font-light text-ink-faint">{description}</p>
      </div>
      {children}
    </div>
  );
}

export default function WorkflowPage() {
  const pageRef = useRef(null);
  const clearTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const router = useRouter();
  const searchParams = useSearchParams();
  const workflowId = searchParams.get("id");
  const { setHeader } = useHeader();

  const {
    isOpen: isEditOpen,
    open: onEditOpen,
    toggle: onEditOpenChange,
  } = useOverlayState();

  const {
    isOpen: isCreateOpen,
    open: onCreateOpen,
    setOpen: onCreateOpenChange,
  } = useOverlayState();

  const [selectedWorkflow, setSelectedWorkflow] = useState<Workflow | null>(
    null,
  );

  const { workflows, isLoading, error, refetch } = useWorkflows();
  const [exploreWorkflows, setExploreWorkflows] = useState<UseCase[]>([]);
  const [exploreWorkflowsTotal, setExploreWorkflowsTotal] = useState(0);
  const [isLoadingExplore, setIsLoadingExplore] = useState(false);

  const [communityWorkflows, setCommunityWorkflows] = useState<
    CommunityWorkflow[]
  >([]);
  const [isLoadingCommunity, setIsLoadingCommunity] = useState(false);
  const [communityError, setCommunityError] = useState<string | null>(null);

  // Memoize the header component to prevent recreating on every render
  const headerComponent = useMemo(() => <WorkflowsHeader />, []);

  // Set the header synchronously before paint. headerComponent is memoized
  // and setHeader is a stable Zustand action, so this runs once per mount.
  useLayoutEffect(() => {
    setHeader(headerComponent);
    return () => setHeader(null);
  }, [headerComponent, setHeader]);

  // Fetch explore and community workflows once on mount
  useEffect(() => {
    const loadExploreWorkflows = async () => {
      setIsLoadingExplore(true);
      try {
        const response = await workflowApi.getExploreWorkflows(25, 0);
        const useCases = response.workflows.map(convertToUseCase);
        setExploreWorkflows(useCases);
        setExploreWorkflowsTotal(response.total);
      } catch (error) {
        console.error("Error loading explore workflows:", error);
      } finally {
        setIsLoadingExplore(false);
      }
    };

    const loadCommunityWorkflows = async () => {
      setIsLoadingCommunity(true);
      setCommunityError(null);
      try {
        const response = await workflowApi.getCommunityWorkflows(12, 0);
        setCommunityWorkflows(response.workflows);
      } catch (error) {
        console.error("Error loading community workflows:", error);
        setCommunityError(
          error instanceof Error
            ? error.message
            : "Failed to load community workflows",
        );
      } finally {
        setIsLoadingCommunity(false);
      }
    };

    void loadExploreWorkflows();
    void loadCommunityWorkflows();
  }, []);

  // Open the modal from a deep link (`?id=`), reacting ONLY to a genuine
  // `workflowId` change — `workflows` is a dependency only because it may be
  // empty on initial load; the ref guard stops a background refetch from clobbering a selection the user has since navigated away from.
  const openedWorkflowIdRef = useRef<string | null>(null);
  useEffect(() => {
    if (!workflowId) {
      openedWorkflowIdRef.current = null;
      return;
    }
    if (workflowId === openedWorkflowIdRef.current) return;

    const workflow = workflows.find((w) => w.id === workflowId);
    if (workflow) {
      openedWorkflowIdRef.current = workflowId;
      setSelectedWorkflow(workflow);
      onEditOpen();
    }
  }, [workflowId, workflows, onEditOpen]);

  const handleWorkflowDeleted = useCallback(
    (_workflowId: string) => {
      void refetch();
    },
    [refetch],
  );

  const handleWorkflowClick = (workflowId: string) => {
    const workflow = workflows.find((w) => w.id === workflowId);
    if (workflow) {
      router.push(`/workflows?id=${workflowId}`, { scroll: false });
      setSelectedWorkflow(workflow);
      onEditOpen();
    }
  };

  const handleModalClose = (open: boolean) => {
    onEditOpenChange();
    if (!open) {
      router.push("/workflows", { scroll: false });
      if (clearTimeoutRef.current) clearTimeout(clearTimeoutRef.current);
      clearTimeoutRef.current = setTimeout(
        () => setSelectedWorkflow(null),
        300,
      );
    }
  };

  const handleCommunityWorkflowClick = (slug: string) => {
    router.push(`/use-cases/${slug}`);
  };

  let exploreBody: ReactNode = null;
  if (isLoadingExplore) {
    exploreBody = <WorkflowListSkeleton />;
  } else if (exploreWorkflows.length > 0) {
    exploreBody = (
      <UseCaseSection
        options={{
          centered: false,
          hideUserWorkflows: true,
          disableCentering: true,
          noMaxWidth: true,
        }}
        dummySectionRef={pageRef}
        exploreWorkflows={exploreWorkflows}
      />
    );
  }

  return (
    <div
      className="@container space-y-8 overflow-y-auto p-4 sm:p-6 md:p-8"
      ref={pageRef}
    >
      <div className="mb-6">
        <CommunityBanner onCreateWorkflow={onCreateOpen} />
      </div>

      <div className="flex flex-col gap-6">
        {renderGrid({
          items: workflows,
          isLoading,
          error: error ? "Failed to load workflows" : null,
          empty: {
            title: "No workflows yet",
            description: "Create your first workflow to get started",
          },
          onRefetch: refetch,
          renderItem: (workflow) => (
            <UnifiedWorkflowCard
              key={workflow.id}
              workflow={workflow}
              variant="user"
              showActivationStatus={true}
              primaryAction="none"
              onCardClick={() => handleWorkflowClick(workflow.id)}
            />
          ),
        })}
      </div>

      {renderSection(
        "Explore & Discover",
        "See what's possible with real examples that actually work!",
        exploreBody,
        undefined,
        exploreWorkflowsTotal,
      )}

      {renderSection(
        "Community Workflows",
        "Check out what others have built and grab anything that looks useful!",
        isLoadingCommunity ? (
          <WorkflowListSkeleton />
        ) : (
          renderGrid({
            items: communityWorkflows,
            isLoading: false,
            error: communityError,
            empty: {
              title: "No community workflows yet",
              description:
                "Be the first to publish a workflow to the community",
            },
            onRefetch: () => window.location.reload(),
            renderItem: (workflow) => (
              <UnifiedWorkflowCard
                key={workflow.id}
                communityWorkflow={workflow}
                variant="community"
                showCreator={true}
                onCardClick={() => handleCommunityWorkflowClick(workflow.slug)}
              />
            ),
          })
        ),
      )}

      <EditWorkflowModal
        isOpen={isEditOpen}
        onOpenChange={handleModalClose}
        onWorkflowUpdated={() => refetch()}
        onWorkflowDeleted={handleWorkflowDeleted}
        workflow={selectedWorkflow}
      />

      <CreateWorkflowModal
        isOpen={isCreateOpen}
        onOpenChange={onCreateOpenChange}
      />
    </div>
  );
}
