"use client";

import { Modal } from "@heroui/react";
import { modalVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { LazyMascotCustomiser } from "@/features/mascot/components/LazyMascotCustomiser";
import {
  useRefreshedMascot,
  useSaveMascot,
} from "@/features/mascot/hooks/useMascot";
import { useMascotDraft } from "@/features/mascot/hooks/useMascotDraft";

/** The pop-up's contents, mounted anew each time it opens so it starts from what is saved. */
function Makeover({ onClose }: Readonly<{ onClose: () => void }>) {
  const saved = useRefreshedMascot();
  const { mutate: save, isPending } = useSaveMascot();
  const edit = useMascotDraft(saved);
  const { ready, hasChanged } = edit;
  return (
    <>
      <Modal.Header>
        <Modal.Heading>Customise {saved.name}</Modal.Heading>
      </Modal.Header>
      <Modal.Body>
        <div className="h-[70dvh]">
          <LazyMascotCustomiser edit={edit} />
        </div>
      </Modal.Body>
      <Modal.Footer>
        <GaiaButton variant="ghost" onPress={onClose}>
          Cancel
        </GaiaButton>
        <GaiaButton
          isDisabled={!ready || !hasChanged}
          isPending={isPending}
          onPress={() => {
            // It stays open when it could not be saved, with everything still picked.
            if (ready) save(ready, { onSuccess: onClose });
          }}
        >
          Save
        </GaiaButton>
      </Modal.Footer>
    </>
  );
}

interface MascotModalProps {
  isOpen: boolean;
  onClose: () => void;
}

/** Where the user changes their GAIA without leaving the page they are on. */
export function MascotModal({ isOpen, onClose }: Readonly<MascotModalProps>) {
  return (
    <Modal isOpen={isOpen} onOpenChange={(open) => !open && onClose()}>
      <Modal.Backdrop>
        <Modal.Container scroll="inside">
          <Modal.Dialog
            className={modalVariants({ size: "5xl", className: "max-w-5xl" })}
          >
            <Modal.CloseTrigger aria-label="Close" />
            <Makeover onClose={onClose} />
          </Modal.Dialog>
        </Modal.Container>
      </Modal.Backdrop>
    </Modal>
  );
}
