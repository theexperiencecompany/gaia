"use client";

import {
  Description,
  Dropdown,
  DropdownItem,
  DropdownMenu,
  DropdownPopover,
  DropdownTrigger,
  Label,
  Tooltip,
} from "@heroui/react";
import { PlayIcon, RedoIcon, SparklesIcon, ZapIcon } from "@icons";
import { isWorkflowStatusFresh } from "@shared/todos";
import { useCallback, useEffect, useState } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { ChevronDown } from "@/components/shared/icons";
import { Skeleton } from "@/components/ui/skeleton";
import { useWorkflowSelection } from "@/features/chat/hooks/useWorkflowSelection";
import { todoApi } from "@/features/todo/api/todoApi";
import { useTodoWorkflowWebSocket } from "@/features/todo/hooks/useTodoWorkflowWebSocket";
import { workflowApi } from "@/features/workflows/api/workflowApi";
import WorkflowSteps from "@/features/workflows/components/shared/WorkflowSteps";
import { toast } from "@/lib/toast";
import { useTodoStore } from "@/stores/todoStore";
import type { Workflow as WorkflowType } from "@/types/features/workflowTypes";

const regenerationReasons = [
  {
    key: "too_complex",
    label: "Too Complex",
    description: "Simplify with fewer steps",
  },
  {
    key: "missing_functionality",
    label: "Missing Functionality",
    description: "Add specific features",
  },
  {
    key: "wrong_tools",
    label: "Wrong Tools",
    description: "Use different integrations",
  },
  {
    key: "alternative_approach",
    label: "Alternative Approach",
    description: "Try a completely different strategy",
  },
] as const;

function extractWorkflowCategories(steps: WorkflowType["steps"]): string[] {
  return [
    ...new Set(steps.map((s) => s.category).filter((c): c is string => !!c)),
  ].slice(0, 3);
}

function toWorkflowRunData(workflow: WorkflowType) {
  return {
    id: workflow.id,
    title: workflow.title,
    description: workflow.description,
    prompt: workflow.prompt,
    steps: workflow.steps.map((step) => ({
      id: step.id,
      title: step.title,
      description: step.description,
      category: step.category,
    })),
  };
}

/**
 * Map a workflow-status payload (API response or prefetch-cache entry) onto
 * the component's local state. Exactly one of the two states applies.
 */
function applyWorkflowStatus(
  status: {
    has_workflow: boolean;
    is_generating: boolean;
    workflow: WorkflowType | null;
  },
  setWorkflow: (workflow: WorkflowType) => void,
  setIsGenerating: (isGenerating: boolean) => void,
): void {
  if (status.is_generating) {
    setIsGenerating(true);
  } else if (status.has_workflow && status.workflow) {
    setWorkflow(status.workflow);
  }
}

interface WorkflowSectionProps {
  hideBg?: boolean;
  todoId: string;
  onWorkflowLinked?: (workflowId: string) => void;
}

/**
 * Unified WorkflowSection with consistent layout across all states.
 * Same header, conditionally rendered content.
 */
export default function WorkflowSection({
  hideBg,
  todoId,
  onWorkflowLinked,
}: Readonly<WorkflowSectionProps>) {
  const [workflow, setWorkflow] = useState<WorkflowType | undefined>();
  const [isGenerating, setIsGenerating] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const { selectWorkflow } = useWorkflowSelection();

  // WebSocket handlers — store updates and toasts are handled by the global
  // useTodoWorkflowGlobalListener; these callbacks only update local component state.
  const handleWorkflowGenerated = useCallback(
    (wf: WorkflowType) => {
      setWorkflow(wf);
      setIsGenerating(false);
      setError(null);
      onWorkflowLinked?.(wf.id);
    },
    [onWorkflowLinked],
  );

  const handleWorkflowFailed = useCallback((errorMsg: string) => {
    setIsGenerating(false);
    setError(errorMsg);
  }, []);

  useTodoWorkflowWebSocket({
    todoId,
    onWorkflowGenerated: handleWorkflowGenerated,
    onWorkflowFailed: handleWorkflowFailed,
  });

  // Fetch on mount — check prefetch cache first for instant display
  useEffect(() => {
    let mounted = true;

    const fetchWorkflow = async () => {
      // Use client-side prefetch cache if fresh (< 30s)
      const cached = useTodoStore.getState().workflowStatusCache[todoId];
      if (isWorkflowStatusFresh(cached)) {
        applyWorkflowStatus(cached, setWorkflow, setIsGenerating);
        return;
      }

      try {
        const status = await todoApi.getWorkflowStatus(todoId);
        if (!mounted) return;
        applyWorkflowStatus(status, setWorkflow, setIsGenerating);
      } catch (err) {
        console.error("Failed to fetch workflow:", err);
      }
    };
    void fetchWorkflow();

    return () => {
      mounted = false;
    };
  }, [todoId]);

  // Generate workflow (initial)
  const handleGenerate = useCallback(async () => {
    if (isGenerating) return;
    setIsGenerating(true);
    setError(null);

    try {
      const result = await todoApi.generateWorkflow(todoId);
      if (result.status === "exists" && result.workflow) {
        setWorkflow(result.workflow);
        setIsGenerating(false);
        onWorkflowLinked?.(result.workflow.id);
        toast.info("Workflow already exists");
      } else if (result.status === "generating") {
        toast.success("Generating workflow...");
      }
    } catch (err) {
      setIsGenerating(false);
      setError(err instanceof Error ? err.message : "Unknown error");
      toast.error("Failed to start workflow generation");
    }
  }, [todoId, isGenerating, onWorkflowLinked]);

  // Regenerate existing workflow with a reason
  const handleRegenerate = useCallback(
    async (reasonKey: string) => {
      if (isGenerating || !workflow) return;
      setIsGenerating(true);
      setError(null);

      const entry = regenerationReasons.find((r) => r.key === reasonKey);
      const reason = entry?.label ?? reasonKey;

      try {
        const response = await workflowApi.regenerateWorkflowSteps(
          workflow.id,
          {
            reason,
            force_different_tools: true,
          },
        );
        if (response.workflow) {
          setWorkflow(response.workflow);
          useTodoStore.getState().updateTodoOptimistic(todoId, {
            workflow_categories: extractWorkflowCategories(
              response.workflow.steps,
            ),
          });
          toast.success("Workflow regenerated!");
        }
        setIsGenerating(false);
      } catch (err) {
        setIsGenerating(false);
        setError(err instanceof Error ? err.message : "Unknown error");
        toast.error("Failed to regenerate workflow");
      }
    },
    [workflow, isGenerating, todoId],
  );

  // Run workflow
  const handleRun = useCallback(() => {
    if (!workflow) {
      return;
    }
    try {
      selectWorkflow(toWorkflowRunData(workflow), { autoSend: true });
    } catch (err) {
      console.error("Failed to select workflow for execution:", err);
    }
  }, [workflow, selectWorkflow]);

  const hasWorkflow = !!workflow;

  return (
    <div className="space-y-3">
      {/* Consistent header for all states */}
      <div className="flex w-full items-center justify-between">
        <div className="flex items-center gap-1 w-full">
          <ZapIcon width={16} height={16} className="text-zinc-400" />
          <h3 className="text-sm font-normal text-zinc-400">
            Suggested Workflow
          </h3>
          {isGenerating && (
            <span className="flex items-center gap-1 text-xs text-accent ml-auto">
              <div className="animate-pulse">
                <SparklesIcon className="h-3 w-3" />
              </div>
              Generating...
            </span>
          )}
        </div>

        {/* Actions - only show when has workflow or error */}
        {(hasWorkflow || error) && (
          <div className="flex items-center gap-2">
            {hasWorkflow ? (
              <Dropdown>
                <DropdownTrigger>
                  <GaiaButton
                    variant="default-soft"
                    size="sm"
                    isPending={isGenerating}
                    isDisabled={isGenerating}
                  >
                    {!isGenerating && (
                      <RedoIcon className="h-4 w-4 text-zinc-400" />
                    )}
                    {isGenerating ? "Regenerating..." : "Regenerate"}
                    {!isGenerating && (
                      <ChevronDown className="h-3 w-3 text-zinc-400" />
                    )}
                  </GaiaButton>
                </DropdownTrigger>
                <DropdownPopover placement="bottom end">
                  <DropdownMenu
                    aria-label="Regeneration reasons"
                    onAction={(key) => handleRegenerate(key as string)}
                    disabledKeys={
                      isGenerating ? regenerationReasons.map((r) => r.key) : []
                    }
                  >
                    {regenerationReasons.map((reason) => (
                      <DropdownItem
                        key={reason.key}
                        id={reason.key}
                        textValue={reason.label}
                      >
                        <Label>{reason.label}</Label>
                        <Description>{reason.description}</Description>
                      </DropdownItem>
                    ))}
                  </DropdownMenu>
                </DropdownPopover>
              </Dropdown>
            ) : (
              <GaiaButton
                aria-label="Regenerate workflow"
                variant="default-soft"
                size="sm"
                onPress={handleGenerate}
                isIconOnly
                isDisabled={isGenerating}
              >
                <RedoIcon
                  className={`h-4 w-4 text-zinc-400 ${isGenerating ? "animate-spin" : ""}`}
                />
              </GaiaButton>
            )}
            {hasWorkflow && (
              <Tooltip>
                <GaiaButton
                  aria-label="Run workflow"
                  variant="success-soft"
                  size="sm"
                  onPress={handleRun}
                  isDisabled={isGenerating}
                  isIconOnly
                >
                  <PlayIcon className="h-4 w-4" />
                </GaiaButton>
                <Tooltip.Content placement="bottom">
                  Run workflow
                </Tooltip.Content>
              </Tooltip>
            )}
          </div>
        )}
      </div>

      {/* Content - conditionally rendered based on state */}
      <div
        className={
          hideBg
            ? "border-0! bg-transparent! shadow-0! outline-0!"
            : "border-zinc-700 bg-zinc-800"
        }
      >
        <div>
          {isGenerating ? (
            <div className="space-y-3">
              {[1, 2, 3].map((i) => (
                <div key={i} className="flex items-start gap-3">
                  <Skeleton className="mt-1 h-6 w-6 rounded-full bg-zinc-600" />
                  <div className="flex-1 space-y-2">
                    <Skeleton className="h-4 w-40 bg-zinc-600" />
                    <Skeleton className="h-3 w-32 bg-zinc-600" />
                  </div>
                </div>
              ))}
            </div>
          ) : hasWorkflow ? (
            <WorkflowSteps steps={workflow.steps} />
          ) : (
            <div className="space-y-4 py-4 text-center">
              <div className="text-zinc-400">
                <SparklesIcon className="mx-auto mb-2 h-8 w-8 text-zinc-500" />
                {error ? (
                  <p className="text-sm text-red-400">
                    Generation failed. Try again?
                  </p>
                ) : (
                  <p className="text-sm">No workflow generated yet</p>
                )}
              </div>
              <GaiaButton
                variant="accent-soft"
                size="sm"
                onPress={handleGenerate}
              >
                <SparklesIcon className="h-4 w-4" />
                {error ? "Retry" : "Generate Workflow"}
              </GaiaButton>
              <p className="mx-auto max-w-sm text-xs text-zinc-500">
                AI will create a step-by-step workflow to help complete this
                todo
              </p>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
