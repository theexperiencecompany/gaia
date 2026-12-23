import { Tabs } from "@heroui/react";
import { Clock04Icon } from "@icons";
import { toneVariants } from "@shared/cards/tone";
import { fillVariants } from "@/components/shared/controlVariants";
import { shapeVariants } from "@/components/shared/shape";
import { tabsVariants } from "@/components/shared/tabsVariants";
import type { Workflow } from "../../api/workflowApi";
import WorkflowExecutionHistory from "../WorkflowExecutionHistory";
import { STEPS_CARD_SURFACE } from "./stepsCardSurface";
import WorkflowStepsPanel from "./WorkflowStepsPanel";
import WorkflowStepsPreviewCard from "./WorkflowStepsPreviewCard";

interface WorkflowRightPanelProps {
  workflow: Workflow | null;
  workflowId: string;
  isGenerating: boolean;
  isRegenerating: boolean;
  regenerationError: string | null;
  onRegenerateWithReason: (reasonKey: string) => void;
  onInitialGeneration: () => void;
  onClearError: () => void;
  isPreview?: boolean;
}

export default function WorkflowRightPanel({
  workflow,
  workflowId,
  isGenerating,
  isRegenerating,
  regenerationError,
  onRegenerateWithReason,
  onInitialGeneration,
  onClearError,
  isPreview = false,
}: WorkflowRightPanelProps) {
  if (isPreview) {
    return <WorkflowStepsPreviewCard steps={workflow?.steps ?? []} />;
  }

  return (
    <div className={STEPS_CARD_SURFACE}>
      <Tabs
        defaultSelectedKey="steps"
        className={tabsVariants({ color: "accent" }).base({
          className: shapeVariants({
            shape: "pill",
            className: "flex w-full shrink-0 flex-col gap-0",
          }),
        })}
      >
        <Tabs.List
          aria-label="Workflow info tabs"
          className={fillVariants({
            fill: "card",
            className: "w-full overflow-x-hidden p-1",
          })}
        >
          <Tabs.Tab
            id="steps"
            className={toneVariants({
              tone: "muted",
              selectedTone: "on-accent",
              className: "font-medium",
            })}
          >
            Steps
            <Tabs.Indicator className="shadow-raised" />
          </Tabs.Tab>
          <Tabs.Tab
            id="history"
            className={toneVariants({
              tone: "muted",
              selectedTone: "on-accent",
              className: "font-medium",
            })}
          >
            <div className="flex items-center gap-2">
              <Clock04Icon className="h-4 w-4" />
              <span>History</span>
            </div>
            <Tabs.Indicator className="shadow-raised" />
          </Tabs.Tab>
        </Tabs.List>
        <Tabs.Panel
          id="steps"
          className="scrollbar-hover min-h-0 flex-1 overflow-y-auto px-1 py-2"
        >
          <WorkflowStepsPanel
            workflow={workflow}
            isGenerating={isGenerating}
            isRegenerating={isRegenerating}
            regenerationError={regenerationError}
            onRegenerateWithReason={onRegenerateWithReason}
            onInitialGeneration={onInitialGeneration}
            onClearError={onClearError}
          />
        </Tabs.Panel>
        <Tabs.Panel
          id="history"
          className="scrollbar-hover min-h-0 flex-1 overflow-y-auto px-1 py-2"
        >
          <WorkflowExecutionHistory workflowId={workflowId} />
        </Tabs.Panel>
      </Tabs>
    </div>
  );
}
