"use client";

import { Kbd, Modal } from "@heroui/react";
import { useEffect, useEffectEvent, useRef } from "react";
import { fillVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";

interface ConfirmationDialogProps {
  isOpen: boolean;
  title?: string;
  message: string;
  confirmText?: string;
  cancelText?: string;
  variant?: "default" | "destructive";
  /** What Enter and the first focus pick; "cancel" when a stranger's content asked. */
  defaultAction?: "confirm" | "cancel";
  isLoading?: boolean;
  onConfirm: () => void | Promise<void>;
  onCancel: () => void;
}

export function ConfirmationDialog({
  isOpen,
  title = "Confirm Action",
  message,
  confirmText = "Confirm",
  cancelText = "Cancel",
  variant = "default",
  defaultAction = "confirm",
  isLoading = false,
  onConfirm,
  onCancel,
}: Readonly<ConfirmationDialogProps>) {
  const defaultButtonRef = useRef<HTMLButtonElement>(null);
  const enterConfirms = defaultAction === "confirm";
  // Track if confirm was just pressed to avoid triggering onCancel
  const confirmPressedRef = useRef(false);

  const handleKeyDown = useEffectEvent((e: KeyboardEvent) => {
    if (!isOpen) return;
    if (e.key === "Enter" && enterConfirms) {
      e.preventDefault();
      confirmPressedRef.current = true;
      void onConfirm();
    } else if (e.key === "Escape") {
      e.preventDefault();
      onCancel();
    }
  });

  useEffect(() => {
    if (!isOpen) {
      // Reset the flag when dialog closes
      confirmPressedRef.current = false;
      return;
    }

    // Focus the default button when dialog opens
    const timer = setTimeout(() => {
      defaultButtonRef.current?.focus();
    }, 100);

    window.addEventListener("keydown", handleKeyDown);
    return () => {
      clearTimeout(timer);
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [isOpen]);

  const handleOpenChange = (open: boolean) => {
    if (!open && !confirmPressedRef.current) {
      onCancel();
    }
  };

  const handleConfirmPress = () => {
    confirmPressedRef.current = true;
    void onConfirm();
  };

  return (
    <Modal isOpen={isOpen} onOpenChange={handleOpenChange}>
      <Modal.Backdrop>
        <Modal.Container>
          <Modal.Dialog>
            <Modal.CloseTrigger aria-label="Close" />
            <Modal.Header className="flex flex-col gap-1">{title}</Modal.Header>
            <Modal.Body>
              <p className="wrap-anywhere whitespace-pre-line">{message}</p>
            </Modal.Body>
            <Modal.Footer>
              <GaiaButton
                ref={enterConfirms ? undefined : defaultButtonRef}
                variant="default-soft"
                tone="body"
                className={fillVariants({ hoverFill: "tint" })}
                onPress={() => {
                  onCancel();
                  handleOpenChange(false);
                }}
                isDisabled={isLoading}
              >
                {cancelText}
                <Kbd>
                  <Kbd.Abbr keyValue="escape" />
                </Kbd>
              </GaiaButton>
              <GaiaButton
                ref={enterConfirms ? defaultButtonRef : undefined}
                onPress={handleConfirmPress}
                variant={variant === "destructive" ? "danger" : "primary"}
                isPending={isLoading}
                isDisabled={isLoading}
              >
                {confirmText}
                {!isLoading && enterConfirms && (
                  <Kbd>
                    <Kbd.Abbr keyValue="enter" />
                  </Kbd>
                )}
              </GaiaButton>
            </Modal.Footer>
          </Modal.Dialog>
        </Modal.Container>
      </Modal.Backdrop>
    </Modal>
  );
}
