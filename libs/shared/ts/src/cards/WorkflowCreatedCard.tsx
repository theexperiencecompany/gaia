import { Box, Button, Chip, Paragraph, Text } from "@card-kit";
import { useWorkflowEditor } from "@card-kit/app";
import { CheckmarkCircle02Icon, FlowIcon, PencilEdit01Icon } from "@icons";
import type { WorkflowCreatedData } from "../chat";
import { surfaceVariants } from "./surface";
import { WorkflowTriggerChip } from "./WorkflowTriggerChip";

interface WorkflowCreatedCardProps {
  workflow: WorkflowCreatedData;
}

/** The receipt for a workflow the agent created without a draft. */
export function WorkflowCreatedCard({
  workflow,
}: Readonly<WorkflowCreatedCardProps>) {
  const { open, isOpening, editor } = useWorkflowEditor(workflow.id);

  return (
    <>
      <Box
        className={surfaceVariants({
          tone: "panel",
          className: "group relative z-1 flex w-full max-w-md flex-col gap-3",
        })}
      >
        <Box className="flex items-start justify-between gap-3">
          <Box className="flex items-center gap-3">
            <Box className="flex size-10 shrink-0 items-center justify-center rounded-xl bg-success-soft">
              <FlowIcon className="size-5 text-success" />
            </Box>
            <Box className="flex flex-col">
              <Text className="line-clamp-2 text-base font-medium leading-tight">
                {workflow.title}
              </Text>
              <Text className="text-xs text-ink-faint">Workflow Created</Text>
            </Box>
          </Box>
          <Chip
            size="sm"
            variant="soft"
            color="success"
            className="shrink-0 text-xs font-medium"
          >
            <CheckmarkCircle02Icon className="size-3" />
            Created
          </Chip>
        </Box>
        <Paragraph className="line-clamp-2 text-xs leading-relaxed text-ink-muted">
          {workflow.description}
        </Paragraph>
        <WorkflowTriggerChip trigger={workflow.trigger_config} />
        <Button
          variant="accent-soft"
          size="sm"
          shape="md"
          isPending={isOpening}
          onPress={open}
          className="mt-1 w-full font-medium"
        >
          <PencilEdit01Icon className="size-3.5" />
          View &amp; Edit
        </Button>
      </Box>

      {editor}
    </>
  );
}
