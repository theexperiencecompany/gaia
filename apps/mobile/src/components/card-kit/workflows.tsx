import type { DraftedWorkflow } from "@gaia/shared/api/generated";
import { WorkflowTriggerChip } from "@gaia/shared/cards/WorkflowTriggerChip";
import type { DraftApproval } from "@gaia/shared/cards/workflow-draft";
import { APPROVAL_COPY, type ApprovalDecision } from "@gaia/shared/chat";
import { useState } from "react";
import { Linking } from "react-native";
import { toast } from "sonner-native";
import { approvalsApi } from "@/features/chat/approvals-api";
import { webUrl } from "@/lib/constants";
import { Button } from "./button";
import { Box, Text } from "./elements";
import { Sheet } from "./sheet";

interface DraftEditorProps {
  draft: DraftedWorkflow;
  approval?: DraftApproval;
  isOpen: boolean;
  onOpenChange: (isOpen: boolean) => void;
}

/** Reviews a drafted workflow as it stands; changing its parts is the web editor's job. */
export function DraftEditor({
  draft,
  approval,
  isOpen,
  onOpenChange,
}: DraftEditorProps) {
  const [deciding, setDeciding] = useState<ApprovalDecision | null>(null);

  const decide = async (decision: ApprovalDecision, approvalId: string) => {
    setDeciding(decision);
    try {
      const { success } = await approvalsApi.postApprovalDecision(approvalId, {
        decision,
        scope: "once",
      });
      if (!success) toast.error(APPROVAL_COPY.alreadyDecided);
      onOpenChange(false);
    } catch {
      toast.error(APPROVAL_COPY.submitFailed);
    } finally {
      setDeciding(null);
    }
  };

  return (
    <Sheet
      title="New workflow"
      isOpen={isOpen}
      onClose={() => onOpenChange(false)}
      footer={
        approval ? (
          <>
            <Button
              fullWidth
              isPending={deciding === "approve"}
              isDisabled={deciding !== null}
              onPress={() => decide("approve", approval.approval_id)}
            >
              <Text>Create workflow</Text>
            </Button>
            <Button
              fullWidth
              variant="default-soft"
              isPending={deciding === "deny"}
              isDisabled={deciding !== null}
              onPress={() => decide("deny", approval.approval_id)}
            >
              <Text>Decline</Text>
            </Button>
          </>
        ) : (
          <Button
            fullWidth
            onPress={() => void Linking.openURL(webUrl("/workflows"))}
          >
            <Text>Create on the web</Text>
          </Button>
        )
      }
    >
      <Text className="text-xl font-semibold text-zinc-100">{draft.title}</Text>
      {draft.description ? (
        <Text className="text-sm text-zinc-400">{draft.description}</Text>
      ) : null}
      <WorkflowTriggerChip trigger={draft.trigger_config} />
      <Box className="rounded-2xl bg-zinc-800 p-4">
        <Text className="text-xs text-zinc-500">What GAIA will do</Text>
        <Text className="mt-1 text-sm text-zinc-200">{draft.prompt}</Text>
      </Box>
    </Sheet>
  );
}

/** The phone has no workflow editor yet, so a created workflow opens on the web. */
export function useWorkflowEditor(workflowId: string) {
  return {
    open: () => void Linking.openURL(webUrl(`/workflows/${workflowId}`)),
    isOpening: false,
    editor: null,
  };
}
