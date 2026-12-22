"use client";

import { Modal } from "@heroui/react";
import type { Mascot } from "@shared/api/generated";
import { useState } from "react";
import { modalVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { MascotCustomiser } from "@/features/mascot/components/MascotCustomiser";
import { useMascot, useSaveMascot } from "@/features/mascot/hooks/useMascot";
import { useMascotDraft } from "@/features/mascot/hooks/useMascotDraft";
import { useMascotIntroduction } from "@/features/mascot/hooks/useMascotIntroduction";
import { useMascotStore } from "@/stores/mascotStore";

interface MakeoverProps {
  saved: Mascot;
  /** Whether it opens as the introduction; its words stay so while it closes. */
  initialIsIntroduction: boolean;
  onSave: (mascot: Mascot) => void;
  onLeave: () => void;
}

/** The pop-up's contents, mounted anew each time it opens so it starts from what is saved. */
function Makeover({
  saved,
  initialIsIntroduction,
  onSave,
  onLeave,
}: MakeoverProps) {
  const [isIntroduction] = useState(initialIsIntroduction);
  const edit = useMascotDraft(saved);
  const { ready } = edit;
  return (
    <>
      <Modal.Header className="items-center text-center">
        <Modal.Heading>
          {isIntroduction ? "Meet your GAIA" : `Customise ${saved.name}`}
        </Modal.Heading>
      </Modal.Header>
      <Modal.Body>
        <MascotCustomiser edit={edit} />
      </Modal.Body>
      <Modal.Footer>
        <GaiaButton variant="ghost" onPress={onLeave}>
          {isIntroduction ? "Skip for now" : "Cancel"}
        </GaiaButton>
        <GaiaButton
          isDisabled={!ready}
          onPress={() => {
            if (ready) onSave(ready);
          }}
        >
          Save
        </GaiaButton>
      </Modal.Footer>
    </>
  );
}

/** Where the user makes GAIA their own: opened from any GAIA, and once by itself after onboarding. */
export function MascotModal() {
  const isIntroduction = useMascotIntroduction();
  const { isCustomiserOpen, closeCustomiser } = useMascotStore();
  const saved = useMascot();
  const { mutate: save } = useSaveMascot();
  const isOpen = isCustomiserOpen || isIntroduction;

  const leave = () => {
    // Skipping keeps the plain GAIA, which is also what stops the introduction coming back.
    if (isIntroduction) save(saved);
    closeCustomiser();
  };

  return (
    <Modal
      isOpen={isOpen}
      onOpenChange={(open) => {
        if (!open) leave();
      }}
    >
      {/* The introduction ends with a choice, not a stray click beside it. */}
      <Modal.Backdrop variant="blur" isDismissable={!isIntroduction}>
        <Modal.Container scroll="inside">
          <Modal.Dialog
            className={modalVariants({ size: "5xl", className: "max-w-5xl" })}
          >
            <Modal.CloseTrigger aria-label="Close" />
            <Makeover
              saved={saved}
              initialIsIntroduction={isIntroduction}
              onLeave={leave}
              onSave={(mascot) => {
                save(mascot);
                closeCustomiser();
              }}
            />
          </Modal.Dialog>
        </Modal.Container>
      </Modal.Backdrop>
    </Modal>
  );
}
