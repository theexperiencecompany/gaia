"use client";

import { Modal } from "@heroui/react";
import { surfaceVariants } from "@shared/cards/surface";
import { modalVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { IconTile } from "@/components/shared/IconTile";
import { MarkdownRenderer } from "@/features/chat";
import { SkillTargetIcon } from "./SkillTargetIcon";

/** Normalized shape for the shared read-only preview (built-in or user skill). */
export interface SkillPreview {
  name: string;
  description: string;
  /** SKILL.md markdown body. */
  body: string;
  /** Display name of the owning agent (e.g. "General assistant", "Gmail"). */
  groupLabel: string;
  /** Icon key for SkillTargetIcon (subagent/integration id, or "executor"). */
  icon: string;
  /** Optional prefix tag, e.g. "Built-in". */
  badge?: string;
}

interface SkillPreviewModalProps {
  skill: SkillPreview | null;
  onClose: () => void;
}

/** Read-only preview of a skill's SKILL.md — shared by Your Skills and Built-in. */
export function SkillPreviewModal({
  skill,
  onClose,
}: Readonly<SkillPreviewModalProps>) {
  return (
    <Modal>
      <Modal.Backdrop
        isOpen={skill !== null}
        onOpenChange={(isOpen) => {
          if (!isOpen) onClose();
        }}
      >
        <Modal.Container scroll="inside">
          <Modal.Dialog className={modalVariants({ size: "2xl" })}>
            <Modal.CloseTrigger aria-label="Close" />
            {skill && (
              <>
                <Modal.Header className="flex items-center gap-3">
                  <IconTile>
                    <SkillTargetIcon
                      value={skill.icon}
                      icon={skill.icon}
                      size={20}
                    />
                  </IconTile>
                  <div className="min-w-0">
                    <p className="truncate text-base font-semibold text-ink-strong">
                      {skill.name}
                    </p>
                    <p className="text-xs font-normal text-ink-faint">
                      {skill.badge
                        ? `${skill.badge} · ${skill.groupLabel}`
                        : skill.groupLabel}
                    </p>
                  </div>
                </Modal.Header>
                <Modal.Body>
                  {skill.description && (
                    <p className="text-sm text-ink-muted">
                      {skill.description}
                    </p>
                  )}
                  {skill.body && (
                    <div className={surfaceVariants({ tone: "panel" })}>
                      <MarkdownRenderer content={skill.body} hideCodeToolbar />
                    </div>
                  )}
                </Modal.Body>
                <Modal.Footer>
                  <GaiaButton variant="ghost" onPress={onClose}>
                    Close
                  </GaiaButton>
                </Modal.Footer>
              </>
            )}
          </Modal.Dialog>
        </Modal.Container>
      </Modal.Backdrop>
    </Modal>
  );
}
