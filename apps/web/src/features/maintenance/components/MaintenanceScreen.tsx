"use client";

import { RefreshIcon } from "@icons";
import Image from "next/image";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { useMaintenanceStore } from "@/stores/maintenanceStore";

/** Full-screen view shown while the API is switched off for an upgrade. */
export function MaintenanceScreen() {
  const active = useMaintenanceStore((state) => state.active);

  if (!active) return null;

  return (
    <div
      role="alert"
      className="fixed inset-0 z-[9999] flex flex-col items-center justify-center gap-6 bg-zinc-950 px-6 text-center"
    >
      <Image
        src="/images/logos/logo.webp"
        alt="GAIA"
        width={56}
        height={56}
        priority
      />
      <div className="flex max-w-md flex-col gap-3">
        <h1 className="text-2xl font-medium text-zinc-100">
          GAIA is in maintenance mode
        </h1>
        <p className="text-sm text-zinc-400">
          We're upgrading GAIA. Your data is safe. Back in a few minutes.
        </p>
      </div>
      <GaiaButton
        variant="primary"
        onPress={() => globalThis.location.reload()}
      >
        <RefreshIcon />
        Reload
      </GaiaButton>
    </div>
  );
}
