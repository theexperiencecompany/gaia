"use client";

import { Tooltip, useOverlayState } from "@heroui/react";
import { BubbleChatQuestionIcon } from "@icons";
import { GaiaButton } from "@/components/shared/GaiaButton";
import ContactSupportModal from "@/features/support/components/ContactSupportModal";

export default function ContactSupport() {
  const { isOpen, setOpen, open } = useOverlayState();

  return (
    <>
      <div className="flex w-full justify-center">
        <Tooltip>
          <GaiaButton
            shape="pill"
            variant="default-soft"
            fullWidth
            tone="body"
            className="text-left flex justify-center h-7"
            size="sm"
            onPress={open}
          >
            <BubbleChatQuestionIcon width={17} height={17} />
            Contact Support
          </GaiaButton>
          <Tooltip.Content>
            Need support or want a new feature? Talk to us!
          </Tooltip.Content>
        </Tooltip>
      </div>

      <ContactSupportModal
        isOpen={isOpen}
        onOpenChange={() => setOpen(false)}
      />
    </>
  );
}
