"use client";

import { Chip } from "@heroui/react";
import {
  Calendar03Icon,
  Clock01Icon,
  FlashIcon,
  FlowIcon,
  PencilEdit01Icon,
} from "@icons";
import type { DraftedWorkflow } from "@shared/api/generated";
import { useState } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { describeCron } from "../utils/cronUtils";
import WorkflowModal from "./WorkflowModal";
import type { DraftApproval } from "./workflow-modal/draftApproval";

interface WorkflowDraftCardProps {
  draft: DraftedWorkflow;
  /** The approval that creates this draft; absent on an old chat's draft card. */
  approval?: DraftApproval;
}

export default function WorkflowDraftCard({
  draft,
  approval,
}: WorkflowDraftCardProps) {
  const [isModalOpen, setIsModalOpen] = useState(false);
  const trigger = draft.trigger_config;

  const getTriggerDisplay = () => {
    switch (trigger.type) {
      case "manual":
        return {
          label: "Manual",
          icon: <FlashIcon className="size-3.5" />,
          color: "default" as const,
          bgColor: "bg-zinc-700/50",
        };
      case "schedule": {
        const cronLabel = trigger.cron_expression
          ? (describeCron(trigger.cron_expression) ?? trigger.cron_expression)
          : "Scheduled";
        return {
          label: cronLabel,
          icon: <Clock01Icon className="size-3.5" />,
          color: "accent" as const,
          bgColor: "bg-accent/15",
        };
      }
      case "integration":
        return {
          label:
            trigger.trigger_name
              ?.split("_")
              .slice(0, 2)
              .map((w) => w.charAt(0).toUpperCase() + w.slice(1).toLowerCase())
              .join(" ") || "Integration",
          icon: <Calendar03Icon className="size-3.5" />,
          color: "default" as const,
          bgColor: "bg-secondary/15",
        };
      default:
        return {
          label: "Unknown",
          icon: <FlashIcon className="size-3.5" />,
          color: "default" as const,
          bgColor: "bg-zinc-700/50",
        };
    }
  };

  const display = getTriggerDisplay();
  // A decided approval's card is its tool row's chip; the modal outlives it while it saves.
  const showCard = approval === undefined || approval.status === "waiting";

  return (
    <>
      {showCard && (
        <div className="group relative z-1 flex w-full max-w-md flex-col gap-3 rounded-3xl border border-dashed border-warning/40 bg-zinc-800/40 p-4 backdrop-blur-lg transition-colors hover:bg-zinc-700/50">
          <Chip
            size="sm"
            variant="soft"
            color="warning"
            className="absolute -top-2 -right-2"
          >
            <Chip.Label className="text-xs font-semibold">Draft</Chip.Label>
          </Chip>

          <button
            type="button"
            className="flex cursor-pointer flex-col gap-3 text-left"
            onClick={() => setIsModalOpen(true)}
          >
            <div className="flex items-start justify-between gap-3">
              <div className="flex items-center gap-3">
                <div className="on-media icon-tile text-accent flex size-10 shrink-0 items-center justify-center rounded-xl bg-accent/15">
                  <FlowIcon className="size-5 text-accent" />
                </div>
                <div className="flex flex-col">
                  <span className="line-clamp-2 text-base font-medium leading-tight">
                    {draft.title}
                  </span>
                  <span className="text-xs text-warning/80 light:text-warning">
                    Review to create workflow
                  </span>
                </div>
              </div>
              <Chip
                size="sm"
                variant="soft"
                color={display.color}
                className={`${display.bgColor} shrink-0`}
              >
                {display.icon}
                <Chip.Label className="text-xs font-medium">
                  {display.label}
                </Chip.Label>
              </Chip>
            </div>

            <p className="line-clamp-2 text-xs leading-relaxed text-zinc-400">
              {draft.description}
            </p>

            {trigger.type === "integration" && draft.runs_only_when && (
              <p className="line-clamp-2 text-xs leading-relaxed text-zinc-400">
                Runs only when: {draft.runs_only_when}
              </p>
            )}

            {trigger.type === "integration" && (
              <p className="text-xs text-zinc-500">
                Configure trigger settings to complete setup
              </p>
            )}
          </button>

          <GaiaButton
            variant="accent-soft"
            size="sm"
            shape="md"
            onPress={() => setIsModalOpen(true)}
            className="mt-1 w-full font-medium"
          >
            <PencilEdit01Icon className="size-3.5" />
            Review &amp; Create
          </GaiaButton>
        </div>
      )}

      {isModalOpen && (
        <WorkflowModal
          isOpen={isModalOpen}
          onOpenChange={setIsModalOpen}
          mode="create"
          draftData={draft}
          draftApproval={approval}
        />
      )}
    </>
  );
}
