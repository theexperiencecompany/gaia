"use client";

import { Modal } from "@heroui/react";
import { ACCOUNT_DELETION_COPY, deletionFacts } from "@shared/settings";
import { useState } from "react";
import { FormError } from "@/components/shared/FormError";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { SettingsRow } from "@/features/settings/components/ui/SettingsRow";
import { useDeleteAccount } from "@/features/settings/hooks/useAccountDeletion";

/** Deletes the signed-in account, after saying what that ends. Renders nothing where it is switched off. */
export function DeleteAccountRow() {
  const { status, deleteAccount, isDeleting, error, clearError } =
    useDeleteAccount();
  const [isOpen, setIsOpen] = useState(false);

  if (!status?.available) return null;

  const setOpen = (open: boolean) => {
    if (open) clearError();
    setIsOpen(open);
  };

  return (
    <>
      <SettingsRow
        label={ACCOUNT_DELETION_COPY.row}
        description={ACCOUNT_DELETION_COPY.rowDetail}
      >
        <GaiaButton
          variant="danger-soft"
          size="sm"
          onPress={() => setOpen(true)}
        >
          {ACCOUNT_DELETION_COPY.row}
        </GaiaButton>
      </SettingsRow>
      <Modal isOpen={isOpen} onOpenChange={setOpen}>
        <Modal.Backdrop isDismissable={!isDeleting}>
          <Modal.Container>
            <Modal.Dialog>
              <Modal.CloseTrigger aria-label="Close" />
              <Modal.Header>
                <Modal.Heading>
                  {ACCOUNT_DELETION_COPY.confirmTitle}
                </Modal.Heading>
              </Modal.Header>
              <Modal.Body className="flex flex-col gap-3">
                {deletionFacts(status).map((fact) => (
                  <p key={fact} className="text-sm text-pretty text-zinc-300">
                    {fact}
                  </p>
                ))}
                {error && <FormError>{error}</FormError>}
              </Modal.Body>
              <Modal.Footer>
                <GaiaButton
                  variant="ghost"
                  shape="md"
                  isDisabled={isDeleting}
                  onPress={() => setOpen(false)}
                >
                  {ACCOUNT_DELETION_COPY.cancel}
                </GaiaButton>
                <GaiaButton
                  variant="danger"
                  shape="md"
                  isPending={isDeleting}
                  onPress={() => deleteAccount()}
                >
                  {ACCOUNT_DELETION_COPY.confirm}
                </GaiaButton>
              </Modal.Footer>
            </Modal.Dialog>
          </Modal.Container>
        </Modal.Backdrop>
      </Modal>
    </>
  );
}
