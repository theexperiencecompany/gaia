"use client";

import { Input, Modal, TextField } from "@heroui/react";
import { useState } from "react";
import { inputVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import useMediaQuery from "@/hooks/ui/useMediaQuery";
import type { BrowserPageQuestion } from "@/types/features/browserTaskTypes";
import { TOUCH_SCREEN_QUERY } from "../constants";

interface PageQuestionDialogProps {
  question: BrowserPageQuestion;
  answer: (number: number, accept: boolean, text?: string) => void;
}

/** What the page asks and waits on, which its picture never shows. Closing it answers no. */
export function PageQuestionDialog({
  question,
  answer,
}: Readonly<PageQuestionDialogProps>) {
  const { number, kind, message, site } = question;
  const [typed, setTyped] = useState<string | null>(null);
  const text = typed ?? question.answer;
  // A phone's keyboard, coming up with the dialog, keeps it from being seen for most of a second.
  const touch = useMediaQuery(TOUCH_SCREEN_QUERY);
  const leaving = kind === "beforeunload";
  const accept = () =>
    answer(number, true, kind === "prompt" ? text : undefined);
  return (
    <Modal isOpen onOpenChange={() => answer(number, false)}>
      <Modal.Backdrop isDismissable={false}>
        <Modal.Container size="sm" placement="center">
          <Modal.Dialog role="alertdialog">
            <Modal.Header>
              <Modal.Heading>
                {leaving ? "Leave this page?" : `${site ?? "This page"} says`}
              </Modal.Heading>
            </Modal.Header>
            <Modal.Body className="flex flex-col gap-3">
              <p className="max-h-60 overflow-y-auto whitespace-pre-line break-words text-ink-muted text-sm">
                {leaving ? "Changes you made may not be saved." : message}
              </p>
              {kind === "prompt" && (
                <TextField
                  aria-label={message || "Your answer"}
                  value={text}
                  onChange={setTyped}
                  onKeyDown={(e) => e.key === "Enter" && accept()}
                >
                  <Input autoFocus={!touch} className={inputVariants()} />
                </TextField>
              )}
            </Modal.Body>
            <Modal.Footer>
              {kind !== "alert" && (
                <GaiaButton
                  variant="ghost"
                  onPress={() => answer(number, false)}
                >
                  {leaving ? "Stay" : "Cancel"}
                </GaiaButton>
              )}
              <GaiaButton variant="primary" onPress={accept}>
                {leaving ? "Leave" : "OK"}
              </GaiaButton>
            </Modal.Footer>
          </Modal.Dialog>
        </Modal.Container>
      </Modal.Backdrop>
    </Modal>
  );
}
