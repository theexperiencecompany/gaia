"use client";

import { ModalBody } from "@heroui/react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import type { PaywallCopy } from "../constants";
import { AccountSettingsLink } from "./AccountSettingsLink";
import { LogOutLink } from "./LogOutLink";

interface UpgradeModalPaymentFailedProps {
  copy: PaywallCopy;
  onFix: () => void;
  onLogout: () => void;
}

/** The wall for a subscription on hold: it sells nothing, since a second one would bill them twice. */
export function UpgradeModalPaymentFailed({
  copy,
  onFix,
  onLogout,
}: Readonly<UpgradeModalPaymentFailedProps>) {
  return (
    <ModalBody>
      <div className="mb-5 flex flex-col items-center gap-1.5 text-center">
        <h2 className="font-serif text-4xl font-normal tracking-tight text-balance">
          {copy.heading}
        </h2>
        <p className="text-sm font-light text-ink-muted">{copy.body}</p>
      </div>
      <GaiaButton fullWidth onPress={onFix}>
        {copy.subscribeCta}
      </GaiaButton>
      <div className="mt-3 flex justify-center gap-4">
        <AccountSettingsLink />
        <LogOutLink onLogout={onLogout} />
      </div>
    </ModalBody>
  );
}
