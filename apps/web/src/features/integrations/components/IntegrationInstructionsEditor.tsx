"use client";

import { Skeleton } from "@heroui/react";
import { NoteEditIcon } from "@icons";
import type { MyIntegrationItem } from "@shared/api/generated";
import { surfaceVariants } from "@shared/cards/surface";
import { useState } from "react";
import { Press } from "@/components/card-kit/press";
import { IconTile } from "@/components/shared/IconTile";
import { ChevronRight } from "@/components/shared/icons";
import { TruncatedText } from "@/components/shared/TruncatedText";
import { useInstructions } from "@/features/instructions";
import { instructionsPreview } from "@/features/integrations/utils/instructionsPreview";
import { IntegrationInstructionsModal } from "./IntegrationInstructionsModal";

interface IntegrationInstructionsEditorProps {
  integration: MyIntegrationItem;
  toolNames: string[];
}

export const IntegrationInstructionsEditor = ({
  integration,
  toolNames,
}: IntegrationInstructionsEditorProps) => {
  const instructions = useInstructions(integration.id);
  const [isOpen, setIsOpen] = useState(false);
  const onOpen = () => setIsOpen(true);
  const onClose = () => setIsOpen(false);

  const preview = instructionsPreview(instructions.instructions?.content ?? "");
  const subtitle = instructions.loadFailed
    ? "Couldn't load your instructions"
    : preview || `Teach GAIA how you use ${integration.name}`;

  if (instructions.isLoading) {
    return (
      <div
        className={surfaceVariants({
          tone: "panel",
          size: "sm",
          className: "flex w-full items-center gap-3",
        })}
      >
        <Skeleton className="size-9 rounded-xl" />
        <div className="flex-1 space-y-1.5">
          <Skeleton className="h-3.5 w-32 rounded-lg" />
          <Skeleton className="h-3 w-44 rounded-lg" />
        </div>
      </div>
    );
  }

  return (
    <>
      <Press
        onPress={onOpen}
        className={surfaceVariants({
          tone: "panel",
          size: "sm",
          className:
            "group flex w-full cursor-pointer items-center gap-3 text-left transition-colors hover:bg-card-hover",
        })}
      >
        <IconTile tone="accent">
          <NoteEditIcon className="size-5 text-accent" />
        </IconTile>
        <div className="min-w-0 flex-1">
          <p className="text-sm font-medium text-ink">Custom instructions</p>
          <div className="text-xs text-ink-faint">
            <TruncatedText>{subtitle}</TruncatedText>
          </div>
        </div>
        <ChevronRight className="size-4 shrink-0 text-ink-faint transition-transform group-hover:translate-x-0.5" />
      </Press>

      <IntegrationInstructionsModal
        isOpen={isOpen}
        onClose={onClose}
        integration={integration}
        instructions={instructions}
        toolNames={toolNames}
      />
    </>
  );
};
