"use client";

import { Modal } from "@heroui/react";
import { zodResolver } from "@hookform/resolvers/zod";
import type { DraftedWorkflow } from "@shared/api/generated";
import { useEffect, useReducer, useRef, useState } from "react";
import { useForm } from "react-hook-form";
import { useHotkeys } from "react-hotkeys-hook";
import { ConfirmationDialog } from "@/components/shared/ConfirmationDialog";
import {
  modalVariants,
  overlayVariants,
} from "@/components/shared/controlVariants";
import type { DraftApproval } from "@/features/workflows/components/workflow-modal/draftApproval";
import {
  initialWorkflowModalUiState,
  workflowModalUiReducer,
} from "@/features/workflows/components/workflow-modal/modalState";
import { useWorkflowModalActions } from "@/features/workflows/components/workflow-modal/useWorkflowModalActions";
import { useWorkflowSaveGate } from "@/features/workflows/components/workflow-modal/useWorkflowSaveGate";
import WorkflowLoadingState from "@/features/workflows/components/workflow-modal/WorkflowLoadingState";
import WorkflowModalFormView from "@/features/workflows/components/workflow-modal/WorkflowModalFormView";
import { usePlatform } from "@/hooks/ui/usePlatform";
import { getUserHomeTimezone } from "@/lib/timezone";
import type { PublicWorkflowStep } from "@/types/features/workflowTypes";
import type { Workflow } from "../api/workflowApi";
import {
  getDefaultFormValues,
  type WorkflowFormData,
  workflowFormSchema,
  workflowToFormData,
} from "../schemas/workflowFormSchema";
import { useTriggerSchemas } from "../triggers/hooks/useTriggerSchemas";
import { createDefaultTriggerConfig } from "../triggers/registry";
import { findTriggerSchema } from "../triggers/utils";

export interface WorkflowModalProps {
  isOpen: boolean;
  onOpenChange: (open: boolean) => void;
  onWorkflowSaved?: (workflowId: string) => void;
  onWorkflowDeleted?: (workflowId: string) => void;
  mode: "create" | "edit" | "preview";
  existingWorkflow?: Workflow | null;
  /** Pre-fill form from AI-generated draft data */
  draftData?: DraftedWorkflow | null;
  /** Create through this approval: saving approves it with the form's values. */
  draftApproval?: DraftApproval;
  /**
   * Pre-built steps from a public/community workflow. When provided:
   * - the steps are forwarded to create so the backend skips regeneration
   * - the integration chip selector is hidden
   * - a read-only preview panel renders alongside the form
   */
  predefinedSteps?: PublicWorkflowStep[];
  /**
   * When true, the create button shows "Create and Send" and the workflow is
   * immediately executed in the chat after creation.
   */
  createAndSend?: boolean;
}

// Build the initial form values for a create-mode modal seeded from an
// AI-generated draft, normalizing its trigger into the form's shape.
function buildDraftFormValues(
  draft: DraftedWorkflow,
  triggerSchemas: Parameters<typeof findTriggerSchema>[0],
): WorkflowFormData {
  const trigger = draft.trigger_config;
  const activeTab =
    trigger.type === "schedule"
      ? "schedule"
      : trigger.type === "integration"
        ? "trigger"
        : "manual";

  let triggerConfig: WorkflowFormData["trigger_config"];
  let selectedTriggerValue = "";

  if (trigger.type === "schedule") {
    triggerConfig = {
      type: "schedule" as const,
      enabled: true,
      cron_expression: trigger.cron_expression || "0 9 * * *",
      timezone: trigger.timezone || getUserHomeTimezone(),
    };
  } else if (trigger.type === "integration" && trigger.trigger_name) {
    // Normalize trigger_name: backend may return composio_slug, frontend needs slug
    const schema = findTriggerSchema(triggerSchemas, trigger.trigger_name);
    const normalizedSlug = schema?.slug ?? trigger.trigger_name;

    const defaultConfig = createDefaultTriggerConfig(normalizedSlug);
    if (defaultConfig) {
      // The agent may have filled the trigger's settings; they win over the defaults.
      triggerConfig = {
        ...defaultConfig,
        trigger_slug: normalizedSlug,
        trigger_data: {
          ...defaultConfig.trigger_data,
          ...trigger.trigger_data,
          trigger_name: normalizedSlug,
        },
      };
    } else {
      triggerConfig = {
        type: normalizedSlug,
        enabled: true,
        trigger_name: normalizedSlug,
      };
    }
    selectedTriggerValue = normalizedSlug;
  } else {
    triggerConfig = {
      type: "manual" as const,
      enabled: true,
    };
  }

  return {
    title: draft.title,
    description: draft.description || undefined,
    prompt: draft.prompt,
    icon: draft.icon ?? null,
    icon_color: draft.icon_color ?? null,
    activeTab,
    selectedTrigger: selectedTriggerValue,
    trigger_config: triggerConfig,
    // The agent chose it from what the user asked for.
    delivery: draft.delivery,
    delivery_channel: draft.delivery_channel ?? null,
    gate: { condition: draft.runs_only_when ?? "", enabled: true },
  };
}

export default function WorkflowModalDialog({
  isOpen,
  onOpenChange,
  onWorkflowSaved,
  onWorkflowDeleted,
  mode,
  existingWorkflow,
  draftData,
  draftApproval,
  predefinedSteps,
  createAndSend = false,
}: WorkflowModalProps) {
  const hasPredefinedSteps = !!predefinedSteps && predefinedSteps.length > 0;
  // Two-column (form + side panel) for edit/preview and community-step create;
  // plain create is a single comfortable column.
  const isTwoColumn = mode !== "create" || hasPredefinedSteps;

  // Single source of truth for workflow data
  const [currentWorkflow, setCurrentWorkflow] = useState<Workflow | null>(null);

  // Fetch trigger schemas for slug normalization
  const { data: triggerSchemas } = useTriggerSchemas();

  // Modal-local UI state (phase, loading flags, activation)
  const [ui, dispatch] = useReducer(
    workflowModalUiReducer,
    initialWorkflowModalUiState,
  );

  // React Hook Form setup
  const form = useForm<WorkflowFormData>({
    resolver: zodResolver(workflowFormSchema),
    defaultValues: getDefaultFormValues(),
  });

  const {
    control,
    handleSubmit,
    reset: resetFormValues,
    setValue,
    watch,
    // Reading dirtyFields is what makes the form track them, for keepDirtyValues below.
    formState: { errors, dirtyFields: _dirtyFields },
  } = form;

  // Watch form data for change detection
  const formData = watch();

  const handleClose = () => {
    // Reset is handled by the close-animation effect — calling it here would
    // blank the form while the modal is still visibly fading out.
    onOpenChange(false);
  };

  // All mutating actions plus their loading flags and derived integration data
  const actions = useWorkflowModalActions({
    mode,
    existingWorkflow,
    currentWorkflow,
    setCurrentWorkflow,
    formData,
    triggerSchemas,
    hasPredefinedSteps,
    predefinedSteps,
    draftApproval,
    createAndSend,
    onWorkflowSaved,
    onWorkflowDeleted,
    handleClose,
    ui,
    dispatch,
  });

  // Defer the form reset until after the modal's exit animation (250ms, matching
  // HeroUI's transition) — resetting synchronously would blank the visible
  // fields while the modal is still fading out, reading as an abrupt close.
  useEffect(() => {
    if (isOpen) return;
    const timer = globalThis.setTimeout(() => {
      // Only clear the form fields here — NOT the creation phase. Resetting the
      // phase to "form" mid-fade would flash the form/button view over the
      // terminal "success" screen on the way out. The phase is reset on open.
      resetFormValues(getDefaultFormValues());
    }, 250);
    return () => globalThis.clearTimeout(timer);
  }, [isOpen, resetFormValues]);

  // Reset the creation phase to a clean "form" when the modal OPENS (false ->
  // true transition only), so each session starts fresh without flashing the
  // previous session's success/error screen during the close animation.
  const wasOpenRef = useRef(false);
  useEffect(() => {
    if (isOpen && !wasOpenRef.current) {
      console.debug("[workflow:modal] opened -> resetting creation phase", {
        mode,
      });
      dispatch({ type: "resetToForm" });
      actions.clearCreationError();
    }
    wasOpenRef.current = isOpen;
  }, [isOpen, actions.clearCreationError, mode]);

  // Sync the local copy from the prop only when a DIFFERENT workflow is passed
  // — a background refetch re-passes the SAME workflow with possibly-stale
  // steps, so syncing on every change would clobber freshly-regenerated ones; adjusting during render lets React discard the stale frame before painting.
  const [syncedWorkflowId, setSyncedWorkflowId] = useState<string | null>(null);
  const nextWorkflowId = existingWorkflow?.id ?? null;
  if (nextWorkflowId !== syncedWorkflowId) {
    setSyncedWorkflowId(nextWorkflowId);
    setCurrentWorkflow(existingWorkflow ?? null);
  }

  // Initialize form data based on mode and currentWorkflow
  useEffect(() => {
    if ((mode === "edit" || mode === "preview") && currentWorkflow) {
      const formValues = workflowToFormData(currentWorkflow);
      resetFormValues(formValues);
      // Initialize activation state from current workflow
      dispatch({ type: "activated", value: currentWorkflow.activated });
      // Reset to form phase for edit mode
      dispatch({ type: "phase", phase: "form" });
      return;
    }

    // Handle draft data from AI-generated workflow
    if (mode === "create" && draftData) {
      resetFormValues(buildDraftFormValues(draftData, undefined));
      dispatch({ type: "activated", value: true });
      dispatch({ type: "phase", phase: "form" });
      return;
    }

    // Reset to default for create mode
    resetFormValues(getDefaultFormValues());
    dispatch({ type: "activated", value: true });
    dispatch({ type: "phase", phase: "form" });
  }, [mode, currentWorkflow, draftData, resetFormValues]);

  // The trigger list can load after the form opens: it completes a draft's trigger
  // and keeps whatever was edited meanwhile. Nothing else in the form depends on it.
  useEffect(() => {
    if (mode !== "create" || !draftData || !triggerSchemas) return;
    resetFormValues(buildDraftFormValues(draftData, triggerSchemas), {
      keepDirtyValues: true,
    });
  }, [mode, draftData, triggerSchemas, resetFormValues]);

  // Save-readiness rules (change detection + disabled state)
  const { isSaveDisabled } = useWorkflowSaveGate({
    mode,
    existingWorkflow,
    formData,
    selectedIntegrationSlugs: actions.selectedIntegrationSlugs,
    missingTriggerIntegration: actions.missingTriggerIntegration,
    isCreating: actions.isCreating,
  });

  // Keyboard shortcut: Escape to close modal
  useHotkeys(
    "escape",
    () => {
      if (isOpen && ui.creationPhase === "form") {
        handleClose();
      }
    },
    { enableOnFormTags: true, enabled: isOpen && ui.creationPhase === "form" },
    [isOpen, ui.creationPhase],
  );

  // Keyboard shortcut: Mod+Enter to save
  useHotkeys(
    "mod+enter",
    () => {
      if (
        isOpen &&
        ui.creationPhase === "form" &&
        mode !== "preview" &&
        !isSaveDisabled()
      ) {
        handleSubmit(actions.handleSave)();
      }
    },
    {
      enableOnFormTags: true,
      enabled: isOpen && ui.creationPhase === "form" && mode !== "preview",
    },
    [isOpen, ui.creationPhase, isSaveDisabled, mode],
  );

  const getButtonText = () => {
    if (mode === "edit") return actions.isCreating ? "Saving..." : "Save";
    if (createAndSend)
      return actions.isCreating ? "Creating..." : "Create and Send";
    return actions.isCreating ? "Creating..." : "Create Workflow";
  };

  // Platform detection for keyboard shortcuts
  const { modifierKeyName } = usePlatform();

  return (
    <>
      <Modal isOpen={isOpen} onOpenChange={onOpenChange}>
        <Modal.Backdrop variant="blur">
          <Modal.Container>
            {/* Two-column mode uses a definite height so the side panel's
                flex/overflow chain (h-full → min-h-0 → overflow-y-auto) resolves
                and the Steps panel doesn't clip. */}
            <Modal.Dialog
              className={overlayVariants({
                surface: "secondary",
                className: isTwoColumn
                  ? modalVariants({
                      inset: "none",
                      className: "h-[85vh] max-h-208 max-w-6xl",
                    })
                  : modalVariants({
                      size: "4xl",
                      inset: "none",
                      className: "max-h-[90vh]",
                    }),
              })}
            >
              <Modal.Body
                className={modalVariants({
                  inset: "none",
                  className: "flex min-h-0 flex-col gap-0",
                })}
              >
                {ui.creationPhase === "form" ? (
                  <WorkflowModalFormView
                    mode={mode}
                    formData={formData}
                    control={control}
                    errors={errors}
                    setValue={setValue}
                    currentWorkflow={currentWorkflow}
                    existingWorkflow={existingWorkflow ?? null}
                    activation={{
                      isActive: ui.isActivated,
                      isToggling: ui.isTogglingActivation,
                    }}
                    missingIntegrations={actions.missingIntegrations}
                    connectingId={actions.connectingId}
                    onConnect={actions.handleConnectIntegration}
                    selectedIntegrationSlugs={actions.selectedIntegrationSlugs}
                    onActivationToggle={actions.handleActivationToggle}
                    onPublishToggle={actions.handlePublishToggle}
                    onViewMarketplace={actions.handleMarketplaceView}
                    onDelete={actions.handleDelete}
                    onResetToDefault={actions.handleResetToDefault}
                    steps={{
                      hasPredefined: hasPredefinedSteps,
                      isGenerating: ui.isGeneratingSteps,
                      isRegenerating: ui.isRegeneratingSteps,
                    }}
                    predefinedSteps={predefinedSteps}
                    regenerationError={ui.regenerationError}
                    onRegenerateWithReason={actions.handleRegenerateWithReason}
                    onInitialGeneration={actions.handleInitialGeneration}
                    onClearError={() =>
                      dispatch({ type: "regenerationError", message: null })
                    }
                    modifierKeyName={modifierKeyName}
                    buttonText={getButtonText()}
                    save={{
                      isDisabled: isSaveDisabled(),
                      isCreating: actions.isCreating,
                    }}
                    onRunWorkflow={actions.handleRunWorkflow}
                    onSubmit={() => handleSubmit(actions.handleSave)()}
                    onClose={handleClose}
                  />
                ) : (
                  <div className="px-6 py-4">
                    <WorkflowLoadingState
                      phase={ui.creationPhase}
                      mode={mode}
                      error={actions.creationError}
                      workflow={currentWorkflow}
                      onClose={handleClose}
                      onRetry={() => dispatch({ type: "phase", phase: "form" })}
                    />
                  </div>
                )}
              </Modal.Body>
            </Modal.Dialog>
          </Modal.Container>
        </Modal.Backdrop>
      </Modal>
      {mode === "edit" && existingWorkflow && (
        <ConfirmationDialog
          isOpen={actions.isDeleteConfirmOpen}
          title="Delete workflow"
          message={`Are you sure you want to delete "${existingWorkflow.title}"? This action cannot be undone.`}
          confirmText="Delete"
          cancelText="Cancel"
          variant="destructive"
          isLoading={actions.isDeleting}
          onConfirm={actions.confirmDelete}
          onCancel={() => actions.setIsDeleteConfirmOpen(false)}
        />
      )}
    </>
  );
}
