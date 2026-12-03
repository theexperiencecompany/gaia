"use client";

import { Chip, Link, Spinner, Switch } from "@heroui/react";
import {
  ArrowDown01Icon,
  BookOpen01Icon,
  ComputerIcon,
  Delete02Icon,
  Folder01Icon,
  Link04Icon,
  ShieldUserIcon,
  SmartPhone01Icon,
} from "@icons";
import type {
  CapabilityCatalogItemResponse,
  CapabilityCatalogResponse,
} from "@shared/api/generated";
import { useState } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import {
  BRIDGE_ADD_COMMAND,
  BRIDGE_CLI_NAME,
  BRIDGE_UP_COMMAND,
  DEVICE_BRIDGE_DOCS_URL,
} from "../constants";
import { useBridge } from "../hooks/useBridge";
import {
  isThisDeviceSupported,
  useDesktopPlatform,
} from "../hooks/useDesktopPlatform";
import { useDevices } from "../hooks/useDevices";
import type { Device } from "../types";
import { ThisMacCard } from "./ThisMacCard";

function humanizeCapability(key: string): string {
  return key.replace(/[._]/g, " ");
}

function setupReason(value: string): string {
  const reason = value.slice("needs_setup".length).replace(/^:/, "");
  return reason ? reason.replace(/_/g, " ") : "setup required";
}

function formatLastSeen(iso: string): string | null {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return null;
  return date.toLocaleString(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  });
}

const SCREEN_CAPTURE_NOTE =
  "Screenshots are not redacted and can capture a visible one-time code.";

function CapabilityToggle({
  item,
  granted,
  isToggling,
  onChange,
  otpNote,
}: {
  item: CapabilityCatalogItemResponse;
  granted: boolean;
  isToggling: boolean;
  onChange: (capability: string, granted: boolean) => void;
  otpNote: string;
}) {
  const note =
    item.key === "sms.otp"
      ? otpNote
      : item.key === "screen_capture"
        ? SCREEN_CAPTURE_NOTE
        : null;

  return (
    <div className="flex items-start justify-between gap-3 rounded-2xl bg-zinc-800 p-3">
      <div className="min-w-0">
        <p className="text-sm font-medium">{humanizeCapability(item.key)}</p>
        <p className="text-pretty text-xs text-zinc-400">{item.description}</p>
        {item.setup_hint && (
          <p className="text-xs text-zinc-500">Setup: {item.setup_hint}</p>
        )}
        {item.works_locked && (
          <p className="text-xs text-zinc-500">
            Works while the phone is locked
          </p>
        )}
        {note && <p className="text-pretty text-xs text-amber-400">{note}</p>}
      </div>
      <Switch
        size="sm"
        isSelected={granted}
        isDisabled={isToggling}
        onChange={(next) => onChange(item.key, next)}
        aria-label={`Grant ${item.key}`}
      >
        <Switch.Content>
          <Switch.Control>
            <Switch.Thumb />
          </Switch.Control>
        </Switch.Content>
      </Switch>
    </div>
  );
}

function CapabilitiesPanel({
  device,
  catalog,
  onGrant,
  onRevokeCapability,
  togglingCapability,
}: {
  device: Device;
  catalog: CapabilityCatalogResponse | null;
  onGrant: (deviceId: string, capability: string) => void;
  onRevokeCapability: (deviceId: string, capability: string) => void;
  togglingCapability: string | null;
}) {
  const [expanded, setExpanded] = useState(false);
  const grants = device.grants ?? [];

  const toolsByNamespace = new Map<string, CapabilityCatalogItemResponse[]>();
  const specials: CapabilityCatalogItemResponse[] = [];
  const events: CapabilityCatalogItemResponse[] = [];
  for (const item of catalog?.items ?? []) {
    if (item.category === "tool") {
      const list = toolsByNamespace.get(item.namespace) ?? [];
      list.push(item);
      toolsByNamespace.set(item.namespace, list);
    } else if (item.category === "special") {
      specials.push(item);
    } else {
      events.push(item);
    }
  }

  const change = (capability: string, next: boolean) => {
    if (next) onGrant(device.id, capability);
    else onRevokeCapability(device.id, capability);
  };

  const renderItems = (items: CapabilityCatalogItemResponse[]) =>
    items.map((item) => (
      <CapabilityToggle
        key={item.key}
        item={item}
        granted={grants.includes(item.key)}
        isToggling={togglingCapability === item.key}
        onChange={change}
        otpNote={catalog?.otp_screenshot_note ?? ""}
      />
    ));

  return (
    <div className="mt-3 rounded-2xl bg-zinc-900">
      <GaiaButton
        variant="ghost"
        size="sm"
        fullWidth
        className="justify-between px-3"
        onPress={() => setExpanded((value) => !value)}
      >
        <span className="flex items-center gap-2 text-sm font-medium">
          <ShieldUserIcon className="size-4 text-zinc-400" />
          Capabilities &amp; permissions
        </span>
        <ArrowDown01Icon
          className={`size-4 text-zinc-400 transition-transform ${
            expanded ? "rotate-180" : ""
          }`}
        />
      </GaiaButton>
      {expanded && (
        <div className="flex flex-col gap-4 px-3 pb-3">
          {catalog === null ? (
            <div className="flex justify-center py-4">
              <Spinner size="sm" />
            </div>
          ) : (
            <>
              {[...toolsByNamespace.entries()].map(([namespace, items]) => (
                <div key={namespace} className="flex flex-col gap-2">
                  <p className="text-xs font-medium uppercase tracking-wide text-zinc-500">
                    {namespace}
                  </p>
                  {renderItems(items)}
                </div>
              ))}
              {specials.length > 0 && (
                <div className="flex flex-col gap-2">
                  <p className="text-xs font-medium uppercase tracking-wide text-zinc-500">
                    Special grants
                  </p>
                  {renderItems(specials)}
                </div>
              )}
              {events.length > 0 && (
                <div className="flex flex-col gap-2">
                  <p className="text-xs font-medium uppercase tracking-wide text-zinc-500">
                    Events
                  </p>
                  {renderItems(events)}
                </div>
              )}
            </>
          )}
        </div>
      )}
    </div>
  );
}

function DeviceRow({
  device,
  catalog,
  onGrant,
  onRevokeCapability,
  togglingCapability,
  onRevoke,
  isRevoking,
}: {
  device: Device;
  catalog: CapabilityCatalogResponse | null;
  onGrant: (deviceId: string, capability: string) => void;
  onRevokeCapability: (deviceId: string, capability: string) => void;
  togglingCapability: string | null;
  onRevoke: (id: string) => void;
  isRevoking: boolean;
}) {
  const isAndroid = device.platform === "android";
  const status = device.capability_status ?? {};
  const needsSetup = Object.entries(status).filter(([, value]) =>
    value.startsWith("needs_setup"),
  );
  const readyCount = Object.values(status).filter(
    (value) => value === "ready",
  ).length;
  const lastSeen = device.last_seen_at
    ? formatLastSeen(device.last_seen_at)
    : null;

  return (
    <div className="rounded-2xl bg-zinc-800 p-4">
      <div className="flex items-start justify-between gap-3">
        <div className="flex items-start gap-3">
          {isAndroid ? (
            <SmartPhone01Icon className="mt-0.5 size-5 text-zinc-400" />
          ) : (
            <ComputerIcon className="mt-0.5 size-5 text-zinc-400" />
          )}
          <div>
            <div className="flex items-center gap-2">
              <span className="font-medium">{device.name}</span>
              <Chip
                size="sm"
                color={device.online ? "success" : "default"}
                variant="soft"
              >
                {device.online ? "Online" : "Offline"}
              </Chip>
            </div>
            <p className="text-sm text-zinc-500">
              {device.platform ?? "unknown"}
              {device.daemon_version ? ` v${device.daemon_version}` : ""}
            </p>
            {lastSeen && (
              <p className="text-xs text-zinc-500">Last seen {lastSeen}</p>
            )}
            {(needsSetup.length > 0 || readyCount > 0) && (
              <div className="mt-2 flex flex-wrap gap-1.5">
                {needsSetup.map(([capability, value]) => (
                  <Chip
                    key={capability}
                    size="sm"
                    variant="soft"
                    color="warning"
                  >
                    {humanizeCapability(capability)} needs {setupReason(value)}
                  </Chip>
                ))}
                {readyCount > 0 && (
                  <Chip size="sm" variant="soft" color="success">
                    {readyCount} ready
                  </Chip>
                )}
              </div>
            )}
          </div>
        </div>
        <GaiaButton
          variant="danger-soft"
          size="sm"
          isPending={isRevoking}
          onPress={() => onRevoke(device.id)}
        >
          <Delete02Icon className="size-4" />
          Revoke
        </GaiaButton>
      </div>

      {device.servers.length > 0 && (
        <div className="mt-3 flex flex-col gap-2">
          {device.servers.map((server) => (
            <div
              key={server.integration_id}
              className="flex items-center gap-2 rounded-2xl bg-zinc-900 p-3 text-sm"
            >
              {server.server_key === "filesystem" ? (
                <Folder01Icon className="size-4 text-zinc-400" />
              ) : (
                <Link04Icon className="size-4 text-zinc-400" />
              )}
              <span>{server.display_name}</span>
            </div>
          ))}
        </div>
      )}

      {!device.online && (
        <div className="mt-3 flex flex-col gap-2 rounded-2xl bg-zinc-900 p-3 text-sm">
          {isAndroid ? (
            <p className="text-pretty text-zinc-400">
              This phone is offline. Open GAIA Bridge on your phone and check
              that the connection is enabled.
            </p>
          ) : (
            <>
              <p className="text-pretty text-zinc-400">
                This device is offline. Run{" "}
                <span className="font-mono text-zinc-200">
                  {BRIDGE_UP_COMMAND}
                </span>{" "}
                on this machine to bring it back online.
              </p>
              <Link
                href={DEVICE_BRIDGE_DOCS_URL}
                target="_blank"
                rel="noreferrer"
                className="text-xs"
              >
                <BookOpen01Icon width={14} height={14} className="mr-1" />
                Setup guide
              </Link>
            </>
          )}
        </div>
      )}

      <CapabilitiesPanel
        device={device}
        catalog={catalog}
        onGrant={onGrant}
        onRevokeCapability={onRevokeCapability}
        togglingCapability={togglingCapability}
      />
    </div>
  );
}

/** The paired CLI/other-machine devices. Excludes "This Mac" (the desktop app's
 * own device, shown as the card above) so it isn't listed twice with a Revoke
 * button that would kill the card's tunnel. */
function PairedDevices({
  showThisMac,
  excludeDeviceId,
}: {
  showThisMac: boolean;
  excludeDeviceId: string | null;
}) {
  const {
    devices,
    isLoading,
    error,
    refetch,
    revokeDevice,
    revokingId,
    catalog,
    grantCapability,
    revokeCapability,
    togglingCapability,
  } = useDevices();
  const otherDevices = devices.filter((d) => d.id !== excludeDeviceId);

  if (isLoading) {
    return (
      <div className="flex justify-center py-10">
        <Spinner />
      </div>
    );
  }

  if (error) {
    return (
      <div className="flex flex-col items-center gap-3 rounded-2xl bg-zinc-800 p-6 text-center text-sm text-zinc-400">
        <span>Couldn&apos;t load your devices.</span>
        <GaiaButton
          size="sm"
          variant="default-soft"
          onPress={() => void refetch()}
        >
          Retry
        </GaiaButton>
      </div>
    );
  }

  if (otherDevices.length === 0) {
    // The "This Mac" card is a working device on its own, so an empty CLI list
    // beneath it needs no "install the CLI" nudge — only the pure-web view does.
    if (showThisMac) return null;
    return (
      <div className="rounded-2xl bg-zinc-800 p-6 text-center text-sm text-zinc-400">
        No devices paired yet. Install the{" "}
        <span className="font-mono">{BRIDGE_CLI_NAME}</span> CLI and run{" "}
        <span className="font-mono">{BRIDGE_ADD_COMMAND}</span> to connect your
        machine.
      </div>
    );
  }

  return (
    <>
      {otherDevices.map((device) => (
        <DeviceRow
          key={device.id}
          device={device}
          catalog={catalog}
          onGrant={grantCapability}
          onRevokeCapability={revokeCapability}
          togglingCapability={togglingCapability}
          onRevoke={revokeDevice}
          isRevoking={revokingId === device.id}
        />
      ))}
    </>
  );
}

export function DevicesManager() {
  // macOS + Linux desktop for now (Windows needs a drive-aware file root); the
  // card stays hidden in the browser.
  const platform = useDesktopPlatform();
  const showThisMac = isThisDeviceSupported(platform);
  // One bridge instance owns the status; the card consumes it and the list uses
  // its deviceId to drop "this computer" from the paired rows.
  const bridge = useBridge();

  return (
    <div className="flex flex-col gap-3">
      {showThisMac && <ThisMacCard bridge={bridge} platform={platform} />}
      <PairedDevices
        showThisMac={showThisMac}
        excludeDeviceId={showThisMac ? bridge.status.deviceId : null}
      />
    </div>
  );
}
