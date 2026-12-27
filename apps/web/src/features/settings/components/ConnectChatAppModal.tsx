"use client";

import { Modal, Spinner } from "@heroui/react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { LinkButton } from "@/components/shared/LinkButton";
import { ScanWithPhone } from "@/components/shared/ScanWithPhone";
import { BOT_PLATFORM_LABELS, type BotPlatform } from "@/config/botPlatforms";

/** What is left to do once the app is open on the bot's chat. */
const LAST_STEP: Partial<Record<BotPlatform, string>> = {
  telegram: "tap Start",
  whatsapp: "press send",
};

export interface ConnectChatAppModalProps {
  isOpen: boolean;
  platform: BotPlatform;
  /** Opens the bot's chat; null while the one-tap code is on its way, undefined when there is no link. */
  link: string | null | undefined;
  /** The link carries a code, so opening it is all there is to it. */
  isOneTap: boolean;
  /** How to link by hand. */
  instructions: string;
  onClose: () => void;
}

/** Connects a chat app from the phone in your hand or the app on this device, and waits for it to land. */
export function ConnectChatAppModal({
  isOpen,
  platform,
  link,
  isOneTap,
  instructions,
  onClose,
}: Readonly<ConnectChatAppModalProps>) {
  const name = BOT_PLATFORM_LABELS[platform];
  const lastStep = isOneTap ? LAST_STEP[platform] : "send /auth";

  return (
    <Modal
      isOpen={isOpen}
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      <Modal.Backdrop>
        <Modal.Container size="sm">
          <Modal.Dialog>
            <Modal.CloseTrigger aria-label="Close" />
            <Modal.Header>
              <Modal.Heading>Connect {name}</Modal.Heading>
            </Modal.Header>
            <Modal.Body className="flex flex-col gap-5">
              {link !== undefined && (
                <>
                  <ScanWithPhone
                    value={link}
                    platform={platform}
                    label={`QR code to connect ${name}`}
                  >
                    Scan, then {lastStep}.
                  </ScanWithPhone>
                  <p className="text-sm text-ink-muted sm:hidden">
                    Open it, then {lastStep}.
                  </p>
                  {link ? (
                    <LinkButton
                      href={link}
                      target="_blank"
                      rel="noopener noreferrer"
                      variant="primary"
                      fullWidth
                    >
                      Open {name}
                    </LinkButton>
                  ) : (
                    <GaiaButton variant="primary" fullWidth isDisabled>
                      Open {name}
                    </GaiaButton>
                  )}
                </>
              )}
              <p className="text-pretty text-xs text-ink-faint">
                {instructions}
              </p>
              <p
                role="status"
                className="flex items-center justify-center gap-2 text-sm text-ink-muted"
              >
                <Spinner size="sm" />
                Waiting for {name}
              </p>
            </Modal.Body>
          </Modal.Dialog>
        </Modal.Container>
      </Modal.Backdrop>
    </Modal>
  );
}
