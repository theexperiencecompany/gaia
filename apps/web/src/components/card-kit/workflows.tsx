import type { DraftedWorkflow } from "@shared/api/generated";
import type { DraftApproval } from "@shared/cards/workflow-draft";
import dynamic from "next/dynamic";
import { useState } from "react";
import {
  type Workflow,
  workflowApi,
} from "@/features/workflows/api/workflowApi";
import { toast } from "@/lib/toast";

const WorkflowModal = dynamic(
  () => import("@/features/workflows/components/WorkflowModal"),
  { ssr: false },
);

interface DraftEditorProps {
  draft: DraftedWorkflow;
  approval?: DraftApproval;
  isOpen: boolean;
  onOpenChange: (isOpen: boolean) => void;
}

/** Where a drafted workflow is reviewed, changed and created. */
export function DraftEditor({
  draft,
  approval,
  isOpen,
  onOpenChange,
}: Readonly<DraftEditorProps>) {
  if (!isOpen) return null;
  return (
    <WorkflowModal
      isOpen
      onOpenChange={onOpenChange}
      mode="create"
      draftData={draft}
      draftApproval={approval}
    />
  );
}

/** Opens a created workflow for editing; `editor` is drawn by the card that asked. */
export function useWorkflowEditor(workflowId: string) {
  const [workflow, setWorkflow] = useState<Workflow | null>(null);
  const [isOpen, setIsOpen] = useState(false);
  const [isOpening, setIsOpening] = useState(false);

  const load = async () => {
    const response = await workflowApi.getWorkflow(workflowId, {
      silent: true,
    });
    setWorkflow(response.workflow);
  };

  const open = async () => {
    setIsOpening(true);
    try {
      await load();
      setIsOpen(true);
    } catch {
      toast.error("Couldn't open this workflow, please try again");
    } finally {
      setIsOpening(false);
    }
  };

  return {
    open,
    isOpening,
    editor: isOpen && workflow && (
      <WorkflowModal
        isOpen
        onOpenChange={setIsOpen}
        mode="edit"
        existingWorkflow={workflow}
      />
    ),
  };
}
