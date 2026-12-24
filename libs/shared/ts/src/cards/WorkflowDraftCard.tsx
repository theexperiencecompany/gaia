import { Box, Button, Chip, Paragraph, Press, Text } from "@card-kit";
import { DraftEditor } from "@card-kit/app";
import { FlowIcon, PencilEdit01Icon } from "@icons";
import { useState } from "react";
import type { DraftedWorkflow } from "../api/generated";
import { surfaceVariants } from "./surface";
import { WorkflowTriggerChip } from "./WorkflowTriggerChip";
import type { DraftApproval } from "./workflow-draft";

interface WorkflowDraftCardProps {
  draft: DraftedWorkflow;
  /** The approval that creates this draft; absent on an old chat's draft card. */
  approval?: DraftApproval;
}

export function WorkflowDraftCard({
  draft,
  approval,
}: Readonly<WorkflowDraftCardProps>) {
  const [isEditorOpen, setIsEditorOpen] = useState(false);
  const trigger = draft.trigger_config;

  // A decided approval's card is its tool row's chip; the modal outlives it while it saves.
  const showCard = approval === undefined || approval.status === "waiting";

  return (
    <>
      {showCard && (
        <Box
          className={surfaceVariants({
            tone: "panel",
            className:
              "group relative z-1 flex w-full max-w-md flex-col gap-3 border border-dashed border-warning-soft transition-colors hover:bg-card-hover",
          })}
        >
          <Chip
            size="sm"
            variant="soft"
            color="warning"
            className="absolute -top-2 -right-2"
          >
            <Chip.Label className="text-xs font-semibold">Draft</Chip.Label>
          </Chip>

          <Press
            className="flex cursor-pointer flex-col gap-3 text-left"
            onPress={() => setIsEditorOpen(true)}
          >
            <Box className="flex flex-wrap items-start justify-between gap-3">
              <Box className="flex min-w-0 items-center gap-3">
                <Box className="flex size-10 shrink-0 items-center justify-center rounded-xl bg-accent-soft">
                  <FlowIcon className="size-5 text-accent" />
                </Box>
                <Box className="flex flex-col">
                  <Text className="line-clamp-2 text-base font-medium leading-tight">
                    {draft.title}
                  </Text>
                  <Text className="text-xs text-warning">
                    Review to create workflow
                  </Text>
                </Box>
              </Box>
              <WorkflowTriggerChip trigger={trigger} />
            </Box>

            <Paragraph className="line-clamp-2 text-xs leading-relaxed text-ink-muted">
              {draft.description}
            </Paragraph>

            {trigger.type === "integration" && draft.runs_only_when && (
              <Paragraph className="line-clamp-2 text-xs leading-relaxed text-ink-muted">
                Runs only when: {draft.runs_only_when}
              </Paragraph>
            )}

            {trigger.type === "integration" && (
              <Paragraph className="text-xs text-ink-faint">
                Configure trigger settings to complete setup
              </Paragraph>
            )}
          </Press>

          <Button
            variant="accent-soft"
            size="sm"
            shape="md"
            onPress={() => setIsEditorOpen(true)}
            className="mt-1 w-full font-medium"
          >
            <PencilEdit01Icon className="size-3.5" />
            Review &amp; Create
          </Button>
        </Box>
      )}

      <DraftEditor
        draft={draft}
        approval={approval}
        isOpen={isEditorOpen}
        onOpenChange={setIsEditorOpen}
      />
    </>
  );
}
