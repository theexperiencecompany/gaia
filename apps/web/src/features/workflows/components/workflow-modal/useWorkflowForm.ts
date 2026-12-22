import { zodResolver } from "@hookform/resolvers/zod";
import type { DraftedWorkflow } from "@shared/api/generated";
import { type Dispatch, useEffect } from "react";
import { useForm } from "react-hook-form";
import type { Workflow } from "@/features/workflows/api/workflowApi";
import {
  getDefaultFormValues,
  type WorkflowFormData,
  workflowFormSchema,
  workflowToFormData,
} from "@/features/workflows/schemas/workflowFormSchema";
import type { TriggerSchema } from "@/features/workflows/triggers/types";
import { buildDraftFormValues } from "./draftFormValues";
import type { WorkflowModalUiAction } from "./modalState";

interface UseWorkflowFormParams {
  isOpen: boolean;
  mode: "create" | "edit" | "preview";
  currentWorkflow: Workflow | null;
  draftData?: DraftedWorkflow | null;
  triggerSchemas: TriggerSchema[] | undefined;
  dispatch: Dispatch<WorkflowModalUiAction>;
}

/** The workflow editor's form, filled from the workflow or draft it opens on. */
export function useWorkflowForm({
  isOpen,
  mode,
  currentWorkflow,
  draftData,
  triggerSchemas,
  dispatch,
}: UseWorkflowFormParams) {
  const form = useForm<WorkflowFormData>({
    resolver: zodResolver(workflowFormSchema),
    defaultValues: getDefaultFormValues(),
  });

  const {
    reset: resetFormValues,
    // Reading dirtyFields is what makes the form track them, for keepDirtyValues below.
    formState: { dirtyFields: _dirtyFields },
  } = form;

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
  }, [mode, currentWorkflow, draftData, resetFormValues, dispatch]);

  // The trigger list can load after the form opens: it completes a draft's trigger
  // and keeps whatever was edited meanwhile. Nothing else in the form depends on it.
  useEffect(() => {
    if (mode !== "create" || !draftData || !triggerSchemas) return;
    resetFormValues(buildDraftFormValues(draftData, triggerSchemas), {
      keepDirtyValues: true,
    });
  }, [mode, draftData, triggerSchemas, resetFormValues]);

  return form;
}
