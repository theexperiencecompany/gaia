"use client";

import { Label, Modal, TextArea, TextField } from "@heroui/react";
import { Copy01Icon } from "@icons";
import type {
  ImportMemoriesRequest,
  MemoryImportSource,
} from "@shared/api/generated";
import Image from "next/image";
import { type ReactNode, useRef, useState } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { LinkButton } from "@/components/shared/LinkButton";
import {
  IMPORT_ASSISTANTS,
  MEMORY_EXPORT_PROMPT,
} from "@/features/memory/constants";
import { copyWithFeedback } from "@/lib/clipboard";
import { toast } from "@/lib/toast";

interface ImportMemoriesModalProps {
  isOpen: boolean;
  onClose: () => void;
  isImporting: boolean;
  onImport: (request: ImportMemoriesRequest) => void;
}

function Step({
  title,
  description,
  children,
}: Readonly<{ title: string; description: string; children: ReactNode }>) {
  return (
    <section className="flex flex-col gap-3">
      <div>
        <h3 className="text-sm font-medium text-ink">{title}</h3>
        <p className="text-sm text-ink-muted">{description}</p>
      </div>
      {children}
    </section>
  );
}

async function copyPrompt() {
  if (await copyWithFeedback(MEMORY_EXPORT_PROMPT)) {
    toast.success("Prompt copied");
  }
}

/** Ask ChatGPT or Claude what it remembers, then paste its answer. */
export function ImportMemoriesModal({
  isOpen,
  onClose,
  isImporting,
  onImport,
}: Readonly<ImportMemoriesModalProps>) {
  const [content, setContent] = useState("");
  // The assistant last opened from here; nothing on screen shows it.
  const source = useRef<MemoryImportSource>("other");

  return (
    <Modal
      isOpen={isOpen}
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      <Modal.Backdrop>
        <Modal.Container size="lg">
          <Modal.Dialog>
            <Modal.CloseTrigger aria-label="Close" />
            <Modal.Header>
              <Modal.Heading>Import memories</Modal.Heading>
            </Modal.Header>
            <Modal.Body className="flex flex-col gap-6">
              <Step
                title="1. Ask your other assistant what it knows"
                description="This opens a new chat with the question typed in. Send it and wait for the list."
              >
                <div className="flex flex-wrap gap-2">
                  {IMPORT_ASSISTANTS.map((assistant) => (
                    <LinkButton
                      key={assistant.source}
                      href={assistant.href}
                      target="_blank"
                      rel="noopener noreferrer"
                      variant="default-soft"
                      onClick={() => {
                        source.current = assistant.source;
                      }}
                    >
                      <Image
                        src={assistant.icon}
                        alt=""
                        width={16}
                        height={16}
                      />
                      Ask {assistant.name}
                    </LinkButton>
                  ))}
                  <GaiaButton variant="ghost" onPress={copyPrompt}>
                    <Copy01Icon className="size-4" />
                    Copy the prompt
                  </GaiaButton>
                </div>
              </Step>
              <Step
                title="2. Paste its answer here"
                description="GAIA sorts it into your memories and skips what it already knows."
              >
                <TextField
                  value={content}
                  onChange={setContent}
                  isDisabled={isImporting}
                >
                  <Label className="sr-only">Your assistant's answer</Label>
                  <TextArea rows={8} placeholder="Paste the whole list" />
                </TextField>
              </Step>
              {isImporting && (
                <p role="status" className="text-sm text-ink-muted">
                  Reading your list. A long one takes a few minutes, and you can
                  close this while it runs.
                </p>
              )}
            </Modal.Body>
            <Modal.Footer>
              <GaiaButton variant="ghost" onPress={onClose}>
                {isImporting ? "Close" : "Cancel"}
              </GaiaButton>
              <GaiaButton
                variant="primary"
                isPending={isImporting}
                isDisabled={!content.trim()}
                onPress={() => onImport({ source: source.current, content })}
              >
                Import
              </GaiaButton>
            </Modal.Footer>
          </Modal.Dialog>
        </Modal.Container>
      </Modal.Backdrop>
    </Modal>
  );
}
