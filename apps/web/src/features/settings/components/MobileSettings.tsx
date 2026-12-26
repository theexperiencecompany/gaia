"use client";

import { SmartPhone01Icon } from "@icons";
import type { QrDevice } from "@shared/api/generated";
import { surfaceVariants } from "@shared/cards/surface";
import { formatDistanceToNow } from "date-fns";
import { useState } from "react";
import { ConfirmationDialog } from "@/components/shared/ConfirmationDialog";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { MascotSpinner } from "@/features/mascot/components/MascotSpinner";
import { PairPhone } from "@/features/mobile-connect/components/PairPhone";
import { useLinkedPhones } from "@/features/mobile-connect/hooks/useLinkedPhones";
import { SettingsPage } from "@/features/settings/components/ui/SettingsPage";
import { SettingsRow } from "@/features/settings/components/ui/SettingsRow";
import { SettingsSection } from "@/features/settings/components/ui/SettingsSection";
import { useConfirmation } from "@/hooks/useConfirmation";

const OS_NAMES: Record<string, string> = { ios: "iOS", android: "Android" };

function phoneDescription(phone: QrDevice): string {
  const os = phone.os_version
    ? `${OS_NAMES[phone.platform] ?? phone.platform} ${phone.os_version}`
    : null;
  const device = [phone.model, os].filter(Boolean).join(", ");
  const linked = `Linked ${formatDistanceToNow(new Date(phone.linked_at), { addSuffix: true })}`;
  return device ? `${device}. ${linked}.` : `${linked}.`;
}

export default function MobileSettings() {
  // Pairing shows until there are more phones than this; zero until one is linked.
  const [pairingFrom, setPairingFrom] = useState(0);
  const { confirm, confirmationProps } = useConfirmation();
  const { phones, isLoading, isError, refetch, unlink, unlinkingId } =
    useLinkedPhones({ waitingPast: pairingFrom });
  const showPairing = phones.length <= pairingFrom;

  const confirmUnlink = async (phone: QrDevice) => {
    const confirmed = await confirm({
      title: `Unlink ${phone.name}?`,
      message: "GAIA signs out on that phone right away.",
      confirmText: "Unlink",
      variant: "destructive",
    });
    if (!confirmed) return;
    setPairingFrom(0);
    unlink(phone.id);
  };

  if (isLoading) {
    return (
      <SettingsPage>
        <div className="flex justify-center py-10">
          <MascotSpinner />
        </div>
      </SettingsPage>
    );
  }

  if (isError && phones.length === 0) {
    return (
      <SettingsPage>
        <div
          className={surfaceVariants({
            size: "lg",
            className:
              "flex flex-col items-center gap-3 text-center text-sm text-ink-muted",
          })}
        >
          <span>Couldn&apos;t load your phones.</span>
          <GaiaButton
            size="sm"
            variant="default-soft"
            onPress={() => void refetch()}
          >
            Retry
          </GaiaButton>
        </div>
      </SettingsPage>
    );
  }

  if (showPairing) {
    return (
      <SettingsPage>
        <PairPhone
          onCancel={phones.length > 0 ? () => setPairingFrom(0) : undefined}
        />
      </SettingsPage>
    );
  }

  return (
    <SettingsPage>
      <SettingsSection>
        {phones.map((phone) => (
          <SettingsRow
            key={phone.id}
            icon={<SmartPhone01Icon className="size-5 text-ink-muted" />}
            label={phone.name}
            description={phoneDescription(phone)}
          >
            <GaiaButton
              data-testid={`unlink-device-${phone.id}`}
              size="sm"
              variant="danger-soft"
              isPending={unlinkingId === phone.id}
              onPress={() => void confirmUnlink(phone)}
            >
              Unlink
            </GaiaButton>
          </SettingsRow>
        ))}
      </SettingsSection>
      <GaiaButton
        data-testid="link-another-device"
        size="sm"
        variant="default-soft"
        onPress={() => setPairingFrom(phones.length)}
      >
        Link another phone
      </GaiaButton>
      <ConfirmationDialog {...confirmationProps} />
    </SettingsPage>
  );
}
