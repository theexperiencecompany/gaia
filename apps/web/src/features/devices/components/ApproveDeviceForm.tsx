"use client";

import { Chip, Separator } from "@heroui/react";
import { CheckmarkCircle02Icon, ComputerIcon } from "@icons";
import {
  BRIDGE_UP_COMMAND,
  normalizePairingCode,
  toApiPairingCode,
} from "@shared/cards/pairing-code";
import { surfaceVariants } from "@shared/cards/surface";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { separatorVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { useConfirmedEmail } from "@/features/auth/hooks/useCurrentUser";
import { devicesApi } from "../api/devicesApi";
import { DEVICE_APPROVED_REDIRECT_MS } from "../constants";
import { usePendingDevice } from "../hooks/usePendingDevice";
import { DeviceSetupGuide } from "./DeviceSetupGuide";
import { PairingCodeInput } from "./PairingCodeInput";
import { PendingDeviceDetails } from "./PendingDeviceDetails";

export function ApproveDeviceForm() {
  const searchParams = useSearchParams();
  const router = useRouter();
  const prefilledCode = searchParams.get("code") ?? "";
  const [code, setCode] = useState(() => normalizePairingCode(prefilledCode));
  const [isApproving, setIsApproving] = useState(false);
  const [approved, setApproved] = useState<string | null>(null);
  const lookup = usePendingDevice(code);
  const accountEmail = useConfirmedEmail();

  // Once paired, take the user back to the devices list on their own rather than
  // leaving them stranded on a terminal success screen.
  useEffect(() => {
    if (!approved) return;
    const timer = setTimeout(
      () => router.push("/settings/devices"),
      DEVICE_APPROVED_REDIRECT_MS,
    );
    return () => clearTimeout(timer);
  }, [approved, router]);

  // The CLI links here with the code already in the URL, so that visitor has
  // finished the setup steps by definition — only show the guide to someone who
  // arrived from Settings and may not have run anything yet.
  const cameFromCli = Boolean(prefilledCode);

  const approve = async () => {
    setIsApproving(true);
    try {
      const result = await devicesApi.approve(toApiPairingCode(code));
      setApproved(result.name);
    } catch {
      // The API client already surfaced the error toast
    } finally {
      setIsApproving(false);
    }
  };

  if (approved) {
    return (
      <div
        className={surfaceVariants({
          size: "lg",
          className: "flex flex-col items-center gap-4 text-center",
        })}
      >
        <CheckmarkCircle02Icon className="size-10 text-success" />
        <div className="flex flex-col gap-1">
          <h2 className="text-lg font-medium">Device paired</h2>
          <p className="text-pretty text-sm text-ink-muted">
            &ldquo;{approved}&rdquo; is now linked. Head back to your terminal
            to finish choosing what it exposes, then run{" "}
            <span className="font-mono">{BRIDGE_UP_COMMAND}</span> to connect.
          </p>
        </div>
        <GaiaButton
          onPress={() => router.push("/settings/devices")}
          variant="primary"
        >
          Manage devices
        </GaiaButton>
      </div>
    );
  }

  return (
    <div
      className={surfaceVariants({ size: "lg", className: "flex flex-col" })}
    >
      <header className="flex gap-3.5 pb-5">
        <div className="flex size-10 shrink-0 items-center justify-center rounded-xl bg-inset">
          <ComputerIcon className="size-5 text-ink-body" />
        </div>
        <div className="flex flex-col gap-1 pt-0.5">
          <div className="flex items-center gap-2">
            <h2 className="text-lg font-medium leading-none">Add a device</h2>
            <Chip size="sm" variant="soft" color="success">
              Beta
            </Chip>
          </div>
          <p className="text-pretty text-sm text-ink-muted">
            {cameFromCli
              ? "Check that this is your device, then approve it."
              : "Connect a machine so GAIA can reach its local MCP servers and files."}
          </p>
        </div>
      </header>

      <Separator className={separatorVariants({ surface: "raised" })} />

      {!cameFromCli && (
        <>
          <div className="py-5">
            <DeviceSetupGuide />
          </div>
          <Separator className={separatorVariants({ surface: "raised" })} />
        </>
      )}

      <div className="flex flex-col gap-3 pt-5">
        <label htmlFor="pairing-code" className="text-sm font-medium text-ink">
          Pairing code
        </label>
        <PairingCodeInput
          value={code}
          onChange={setCode}
          isDisabled={isApproving}
        />
        <PendingDeviceDetails lookup={lookup} accountEmail={accountEmail} />
        <GaiaButton
          isPending={isApproving}
          isDisabled={!lookup.isSuccess || !accountEmail}
          onPress={approve}
          variant="primary"
        >
          Approve device
        </GaiaButton>
      </div>
    </div>
  );
}
