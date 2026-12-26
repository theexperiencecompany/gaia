"use client";

import { Modal, TextArea, TextField } from "@heroui/react";
import { useState } from "react";
import { inputVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";

interface PasteDialogProps {
  onText: (text: string) => void;
  onClose: () => void;
}

/** Somewhere to paste by hand, for a browser that will not hand its clipboard to a button. */
export function PasteDialog({ onText, onClose }: Readonly<PasteDialogProps>) {
  const [text, setText] = useState("");
  const insert = (given: string) => {
    if (given) onText(given);
    onClose();
  };
  return (
    <Modal isOpen onOpenChange={onClose}>
      <Modal.Backdrop>
        <Modal.Container size="sm" placement="center">
          <Modal.Dialog>
            <Modal.CloseTrigger aria-label="Close" />
            <Modal.Header>
              <Modal.Heading>Paste here</Modal.Heading>
            </Modal.Header>
            <Modal.Body className="flex flex-col gap-3">
              <p className="text-ink-muted text-sm">
                Press and hold the box, then tap Paste. It goes straight into
                the page.
              </p>
              <TextField
                aria-label="Text to paste into the page"
                value={text}
                onChange={setText}
                onPaste={(e) => {
                  e.preventDefault();
                  insert(e.clipboardData.getData("text/plain"));
                }}
              >
                <TextArea
                  rows={3}
                  autoComplete="off"
                  className={inputVariants()}
                />
              </TextField>
            </Modal.Body>
            <Modal.Footer>
              <GaiaButton
                variant="primary"
                isDisabled={!text}
                onPress={() => insert(text)}
              >
                Insert
              </GaiaButton>
            </Modal.Footer>
          </Modal.Dialog>
        </Modal.Container>
      </Modal.Backdrop>
    </Modal>
  );
}
