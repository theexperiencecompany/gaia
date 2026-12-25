import { AlertCircleIcon, CheckmarkCircle02Icon } from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { MascotSpinner } from "@/features/mascot/components/MascotSpinner";
import type { Workflow } from "../../api/workflowApi";
import WorkflowSteps from "../shared/WorkflowSteps";

interface WorkflowLoadingStateProps {
  phase: "creating" | "generating" | "error" | "success";
  mode: "create" | "edit" | "preview";
  error?: string | null;
  workflow?: Workflow | null;
  onClose: () => void;
  onRetry: () => void;
}

export default function WorkflowLoadingState({
  phase,
  mode,
  error,
  workflow,
  onClose,
  onRetry,
}: Readonly<WorkflowLoadingStateProps>) {
  if (phase === "error") {
    return (
      <div className="flex min-h-70 flex-col items-center justify-center gap-4 py-8 text-center">
        <div className="rounded-full bg-danger-soft p-4">
          <AlertCircleIcon className="h-8 w-8 text-danger" />
        </div>
        <div>
          <h3 className="text-base font-semibold text-ink">
            {mode === "create" ? "Couldn't create workflow" : "Couldn't update"}
          </h3>
          <p className="mt-1 max-w-sm text-sm text-ink-muted">
            {error ||
              `Something went wrong while ${mode === "create" ? "creating" : "updating"} the workflow.`}
          </p>
        </div>
        <div className="flex gap-2">
          <GaiaButton variant="ghost" onPress={onClose}>
            Cancel
          </GaiaButton>
          <GaiaButton onPress={onRetry} variant="primary">
            Try again
          </GaiaButton>
        </div>
      </div>
    );
  }

  if (phase === "creating" || phase === "generating") {
    return (
      <div className="flex min-h-70 flex-col items-center justify-center gap-4 py-8 text-center">
        <MascotSpinner />
        <div>
          <h3 className="text-base font-semibold text-ink">
            {phase === "generating" ? "Generating steps" : "Creating workflow"}
          </h3>
          <p className="mt-1 text-sm text-ink-muted">
            {phase === "generating"
              ? "Building the plan for your workflow..."
              : "Setting things up and generating steps..."}
          </p>
        </div>
      </div>
    );
  }

  if (phase === "success") {
    return (
      <div className="flex flex-col gap-6 py-6">
        <div className="flex flex-col items-center justify-center gap-3 text-center">
          <div className="rounded-full bg-success-soft p-4">
            <CheckmarkCircle02Icon className="h-8 w-8 text-success" />
          </div>
          <div>
            <h3 className="text-base font-semibold text-ink">
              Workflow {mode === "create" ? "created" : "updated"}
            </h3>
            <p className="mt-1 text-sm text-ink-muted">
              "{workflow?.title || "Untitled Workflow"}" is ready to use
              {workflow?.steps?.length
                ? ` (${workflow.steps.length} steps)`
                : ""}
            </p>
          </div>
          <GaiaButton variant="accent-soft" onPress={onClose}>
            Done
          </GaiaButton>
        </div>

        {workflow?.steps && workflow.steps.length > 0 && (
          <div className="space-y-3">
            <h4 className="text-sm font-medium text-ink">Generated steps</h4>
            <div
              className={surfaceVariants({
                tone: "panel",
                size: "sm",
                className: "max-h-48 overflow-y-auto",
              })}
            >
              <WorkflowSteps steps={workflow.steps} />
            </div>
          </div>
        )}
      </div>
    );
  }

  return null;
}
