"use client";

import { Tooltip, useOverlayState } from "@heroui/react";
import { BubbleChatQuestionIcon } from "@icons";
import { useState } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { clientLazy } from "@/lib/clientLazy";

const ContactSupportModal = clientLazy(
  () => import("@/features/support/components/ContactSupportModal"),
);

export default function ContactSupport() {
  const { isOpen, setOpen, open } = useOverlayState();
  const [hasOpened, setHasOpened] = useState(false);

  const handleOpen = () => {
    setHasOpened(true);
    open();
  };

  return (
    <>
      <div className="flex w-full justify-center">
        <Tooltip>
          <GaiaButton
            variant="default-soft"
            fullWidth
            tone="body"
            className="text-left flex justify-center h-7"
            size="sm"
            onPress={handleOpen}
          >
            <BubbleChatQuestionIcon width={17} height={17} />
            Contact Support
          </GaiaButton>
          <Tooltip.Content>
            Need support or want a new feature? Talk to us!
          </Tooltip.Content>
        </Tooltip>
      </div>

      {hasOpened && (
        <ContactSupportModal
          isOpen={isOpen}
          onOpenChange={() => setOpen(false)}
        />
      )}
    </>
  );
}
