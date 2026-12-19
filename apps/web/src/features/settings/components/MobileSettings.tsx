"use client";

import { Chip } from "@heroui/react";
import { SmartPhone01Icon } from "@icons";
import { useCallback, useEffect, useRef, useState } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { LinkMobileQr } from "@/features/mobile-connect/LinkMobileQr";
import { SettingsPage } from "@/features/settings/components/ui/SettingsPage";

const API_BASE = (process.env.NEXT_PUBLIC_API_BASE_URL ?? "").replace(
  /\/+$/,
  "",
);

interface LinkedDevice {
  id: string;
  name: string;
  model: string | null;
  platform: string;
  os_version: string | null;
  linked_at: string;
  last_seen_at: string | null;
}

function linkedLabel(iso: string): string {
  const minutes = Math.max(
    0,
    Math.floor((Date.now() - new Date(iso).getTime()) / 60_000),
  );
  if (minutes < 1) return "Linked just now";
  if (minutes < 60) return `Linked ${minutes}m ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `Linked ${hours}h ago`;
  return `Linked ${Math.floor(hours / 24)}d ago`;
}

function deviceMeta(device: LinkedDevice): string {
  return (
    [device.model, device.os_version ? `iOS ${device.os_version}` : null]
      .filter(Boolean)
      .join(" · ") || "iPhone"
  );
}

export default function MobileSettings() {
  const [devices, setDevices] = useState<LinkedDevice[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [showQr, setShowQr] = useState(false);
  const [confirmId, setConfirmId] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const previousCount = useRef(0);

  const loadDevices = useCallback(async () => {
    try {
      const response = await fetch(`${API_BASE}/mobile-auth/devices`, {
        credentials: "include",
        headers: { Accept: "application/json" },
      });
      if (!response.ok) throw new Error(String(response.status));
      const data = (await response.json()) as { devices?: LinkedDevice[] };
      const next = data.devices ?? [];
      setDevices(next);
      setFailed(false);
      if (next.length > previousCount.current) setShowQr(false);
      previousCount.current = next.length;
    } catch {
      setFailed(true);
    }
  }, []);

  const unlinkDevice = useCallback(
    async (id: string) => {
      setBusyId(id);
      try {
        const response = await fetch(`${API_BASE}/mobile-auth/devices/${id}`, {
          method: "DELETE",
          credentials: "include",
          headers: { Accept: "application/json" },
        });
        if (!response.ok) throw new Error(String(response.status));
        setConfirmId(null);
        await loadDevices();
      } catch {
        setFailed(true);
      } finally {
        setBusyId(null);
      }
    },
    [loadDevices],
  );

  useEffect(() => {
    void loadDevices();
  }, [loadDevices]);

  const linked = devices ?? [];
  const hasDevices = linked.length > 0;
  const qrVisible = !hasDevices || showQr;

  // Poll only while a QR is on screen, so a claim flips this page to Linked devices.
  useEffect(() => {
    if (!qrVisible) return;
    const timer = window.setInterval(() => void loadDevices(), 2000);
    return () => window.clearInterval(timer);
  }, [loadDevices, qrVisible]);

  if (devices === null) {
    return (
      <SettingsPage>
        <p className="text-sm text-zinc-500">
          {failed ? "Couldn't load linked devices." : "Loading…"}
        </p>
      </SettingsPage>
    );
  }

  return (
    <SettingsPage>
      {qrVisible ? (
        <>
          <header className="flex flex-col gap-1">
            <h2 className="text-lg font-medium">Sign in on your phone</h2>
            <p className="text-sm text-zinc-400">
              Scan the QR with your iPhone Camera, then tap Open in Gaia.
            </p>
          </header>
          <div className="flex justify-center py-2">
            <LinkMobileQr />
          </div>
          {hasDevices ? (
            <div className="flex justify-center">
              <GaiaButton
                size="sm"
                variant="text"
                onPress={() => setShowQr(false)}
              >
                Cancel
              </GaiaButton>
            </div>
          ) : null}
        </>
      ) : (
        <>
          <header className="flex flex-col gap-1">
            <h2 className="text-lg font-medium">Linked devices</h2>
          </header>
          <div className="divide-y divide-zinc-800/60">
            {linked.map((device) => (
              <div
                key={device.id}
                data-testid="linked-device-row"
                className="flex items-center justify-between gap-4 py-3.5"
              >
                <div className="flex min-w-0 items-center gap-3">
                  <span className="flex size-9 shrink-0 items-center justify-center rounded-full bg-white/[0.06] text-zinc-300">
                    <SmartPhone01Icon className="size-5" />
                  </span>
                  <div className="min-w-0">
                    <p className="truncate text-sm text-white">{device.name}</p>
                    <p className="text-xs text-zinc-500">
                      {deviceMeta(device)}
                    </p>
                  </div>
                </div>
                <div className="flex shrink-0 items-center gap-3">
                  {confirmId === device.id ? (
                    <>
                      <span className="text-xs text-zinc-400">Remove?</span>
                      <GaiaButton
                        data-testid="confirm-unlink-device"
                        size="sm"
                        variant="danger-soft"
                        isPending={busyId === device.id}
                        onPress={() => void unlinkDevice(device.id)}
                      >
                        Remove
                      </GaiaButton>
                      <GaiaButton
                        data-testid="cancel-unlink-device"
                        size="sm"
                        variant="text"
                        onPress={() => setConfirmId(null)}
                      >
                        Cancel
                      </GaiaButton>
                    </>
                  ) : (
                    <>
                      <span className="text-xs text-zinc-500">
                        {linkedLabel(device.linked_at)}
                      </span>
                      <Chip size="sm" variant="soft" color="success">
                        <Chip.Label>Active</Chip.Label>
                      </Chip>
                      <GaiaButton
                        data-testid={`unlink-device-${device.id}`}
                        size="sm"
                        variant="text"
                        className="text-red-400 hover:text-red-300"
                        onPress={() => setConfirmId(device.id)}
                      >
                        Remove
                      </GaiaButton>
                    </>
                  )}
                </div>
              </div>
            ))}
          </div>
          <div>
            <GaiaButton
              data-testid="link-another-device"
              size="sm"
              variant="accent-soft"
              onPress={() => setShowQr(true)}
            >
              Link another device
            </GaiaButton>
          </div>
        </>
      )}
    </SettingsPage>
  );
}
