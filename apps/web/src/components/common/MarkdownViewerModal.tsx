"use client";

import { Modal, Spinner } from "@heroui/react";
import { AlertCircleIcon } from "@icons";
import { toneVariants } from "@shared/cards/tone";
import type React from "react";
import {
  hairlineVariants,
  modalVariants,
} from "@/components/shared/controlVariants";
import { EmptyState } from "@/components/shared/EmptyState";
import { MarkdownRenderer } from "@/features/chat";

interface MarkdownViewerModalProps {
  isOpen: boolean;
  onClose: () => void;
  title: string;
  content: string | null;
  isLoading?: boolean;
  hasError?: boolean;
  errorMessage?: string;
}

function renderBody({
  isLoading,
  hasError,
  errorMessage,
  content,
}: {
  isLoading?: boolean;
  hasError?: boolean;
  errorMessage: string;
  content: string | null;
}): React.ReactNode {
  if (isLoading) {
    return (
      <div className="flex items-center justify-center py-16">
        <Spinner size="md" />
      </div>
    );
  }
  if (hasError) {
    return (
      <div className="flex flex-col items-center gap-2 py-12 text-center">
        <AlertCircleIcon width={28} height={28} className="text-danger" />
        <p className="text-sm text-ink-muted">{errorMessage}</p>
      </div>
    );
  }
  if (content) {
    return <MarkdownRenderer content={content} className="text-sm" />;
  }
  return <EmptyState size="card" pose="reading" title="Nothing to read here" />;
}

const MarkdownViewerModal: React.FC<MarkdownViewerModalProps> = ({
  isOpen,
  onClose,
  title,
  content,
  isLoading,
  hasError,
  errorMessage = "Something went wrong while loading this file.",
}) => {
  return (
    <Modal
      isOpen={isOpen}
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      <Modal.Backdrop>
        <Modal.Container>
          <Modal.Dialog
            className={modalVariants({
              size: "3xl",
              surface: "inset",
              className: hairlineVariants(),
            })}
          >
            <Modal.CloseTrigger aria-label="Close" />
            <Modal.Header
              className={hairlineVariants({
                side: "bottom",
                className: "pb-3",
              })}
            >
              <Modal.Heading
                className={toneVariants({
                  tone: "ink",
                  className: "text-sm font-medium",
                })}
              >
                {title}
              </Modal.Heading>
            </Modal.Header>
            <Modal.Body className="py-4">
              {renderBody({ isLoading, hasError, errorMessage, content })}
            </Modal.Body>
          </Modal.Dialog>
        </Modal.Container>
      </Modal.Backdrop>
    </Modal>
  );
};

export default MarkdownViewerModal;
