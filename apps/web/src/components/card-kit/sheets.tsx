import { Modal } from "@heroui/react";
import { toneVariants } from "@shared/cards/tone";
import type { ReactNode } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";

interface FormSheetProps {
  title: string;
  isOpen: boolean;
  onClose: () => void;
  onSave: () => void;
  saveLabel: string;
  children: ReactNode;
}

/** A short form over the card: a dialog here, a bottom sheet on the phone. */
export function FormSheet({
  title,
  isOpen,
  onClose,
  onSave,
  saveLabel,
  children,
}: Readonly<FormSheetProps>) {
  return (
    <Modal
      isOpen={isOpen}
      onOpenChange={(nextOpen) => {
        if (!nextOpen) onClose();
      }}
    >
      <Modal.Backdrop>
        <Modal.Container size="md">
          <Modal.Dialog>
            <Modal.CloseTrigger aria-label="Close" />
            <Modal.Header>{title}</Modal.Header>
            <Modal.Body className="flex flex-col gap-3">{children}</Modal.Body>
            <Modal.Footer>
              <GaiaButton variant="ghost" onPress={onClose}>
                Cancel
              </GaiaButton>
              <GaiaButton onPress={onSave}>{saveLabel}</GaiaButton>
            </Modal.Footer>
          </Modal.Dialog>
        </Modal.Container>
      </Modal.Backdrop>
    </Modal>
  );
}

interface SheetProps {
  title: ReactNode;
  isOpen: boolean;
  onClose: () => void;
  footer: ReactNode;
  children: ReactNode;
}

/** A longer list or review over the chat, with its actions held at the bottom. */
export function Sheet({
  title,
  isOpen,
  onClose,
  footer,
  children,
}: Readonly<SheetProps>) {
  return (
    <Modal
      isOpen={isOpen}
      onOpenChange={(nextOpen) => {
        if (!nextOpen) onClose();
      }}
    >
      <Modal.Backdrop>
        <Modal.Container placement="bottom" size="lg">
          <Modal.Dialog>
            <Modal.CloseTrigger aria-label="Close" />
            <Modal.Header>
              <Modal.Heading
                className={toneVariants({
                  tone: "strong",
                  className: "flex items-center gap-2 text-sm",
                })}
              >
                {title}
              </Modal.Heading>
            </Modal.Header>
            <Modal.Body className="max-h-[50vh] overflow-y-auto">
              {children}
            </Modal.Body>
            <Modal.Footer className="flex items-center justify-between">
              {footer}
            </Modal.Footer>
          </Modal.Dialog>
        </Modal.Container>
      </Modal.Backdrop>
    </Modal>
  );
}
