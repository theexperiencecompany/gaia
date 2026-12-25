"use client";

import {
  Chip,
  Dropdown,
  Popover,
  ScrollShadow,
  SearchField,
  Skeleton,
} from "@heroui/react";
import {
  ArcBrowserIcon,
  ChromeIcon,
  Clock01Icon,
  DatabaseImportIcon,
  Delete02Icon,
  GlobalIcon,
  Location01Icon,
  MoreVerticalIcon,
  RefreshIcon,
  SafariIcon,
  Search01Icon,
} from "@icons";
import { faviconUrl } from "@shared/cards/favicon";
import { surfaceVariants } from "@shared/cards/surface";
import { toneVariants } from "@shared/cards/tone";
import { formatRelativeDate } from "@shared/utils";
import Image from "next/image";
import { type ComponentType, type ReactNode, useEffect, useState } from "react";
import { Press } from "@/components/card-kit/press";
import { ConfirmationDialog } from "@/components/shared/ConfirmationDialog";
import { inputVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { IconTile } from "@/components/shared/IconTile";
import { useConfirmation } from "@/hooks/useConfirmation";
import { useBrowserLogins } from "../hooks/useBrowserLogins";
import type { SavedBrowserLogin } from "../types";
import { ConnectBrowserBanner } from "./ConnectBrowserBanner";
import { ConnectBrowserModal } from "./ConnectBrowserModal";

/** Source value stamped on logins the `gaia connect` CLI imported. */
const IMPORT_SOURCE = "import";
/** While the connect modal is open the tool may upload any second; poll so
 * the new sites appear without a manual refresh. */
const CONNECT_REFETCH_MS = 3000;

/** Real browser logo for a source name, falling back to a globe. */
function browserIcon(
  name: string | null,
): ComponentType<{ className?: string }> {
  switch (name?.toLowerCase()) {
    case "arc":
      return ArcBrowserIcon;
    case "chrome":
      return ChromeIcon;
    case "safari":
      return SafariIcon;
    default:
      return GlobalIcon;
  }
}

function ProvenanceFact({
  icon: Icon,
  heading,
  value,
}: Readonly<{
  icon: ComponentType<{ className?: string }>;
  heading: string;
  value: string;
}>) {
  return (
    <div className="flex items-center gap-3">
      <IconTile>
        <Icon className="size-4 text-ink-muted" />
      </IconTile>
      <div className="min-w-0">
        <p className="text-xs text-ink-faint">{heading}</p>
        <p className="truncate text-sm text-ink">{value}</p>
      </div>
    </div>
  );
}

/** "Imported" chip that reveals where/when the login was imported on hover. */
function ImportedBadge({ login }: Readonly<{ login: SavedBrowserLogin }>) {
  const [open, setOpen] = useState(false);
  const BrowserLogo = browserIcon(login.source_browser);

  return (
    <Popover isOpen={open} onOpenChange={setOpen}>
      <Popover.Trigger>
        <Press
          onMouseEnter={() => setOpen(true)}
          onMouseLeave={() => setOpen(false)}
        >
          <Chip
            size="sm"
            variant="secondary"
            className={toneVariants({ tone: "body" })}
          >
            <Chip.Label>Imported</Chip.Label>
          </Chip>
        </Press>
      </Popover.Trigger>
      <Popover.Content placement="top">
        <div className="flex flex-col gap-3 p-3">
          {login.source_browser && (
            <ProvenanceFact
              icon={BrowserLogo}
              heading="Browser"
              value={login.source_browser}
            />
          )}
          {login.source_ip && (
            <ProvenanceFact
              icon={Location01Icon}
              heading="IP address"
              value={login.source_ip}
            />
          )}
          {login.updated_at && (
            <ProvenanceFact
              icon={Clock01Icon}
              heading="Imported"
              value={formatRelativeDate(login.updated_at)}
            />
          )}
        </div>
      </Popover.Content>
    </Popover>
  );
}

/** "Expires in 42 days" countdown to the TTL; `soon` flags the last week. */
function expiresIn(
  expiresAt: string | null,
): { text: string; soon: boolean } | null {
  if (!expiresAt) return null;
  const days = Math.ceil(
    (new Date(expiresAt).getTime() - Date.now()) / 86_400_000,
  );
  if (days <= 0) return { text: "Expired", soon: true };
  if (days === 1) return { text: "Expires tomorrow", soon: true };
  return { text: `Expires in ${days} days`, soon: days <= 7 };
}

function LoginRow({
  login,
  onForget,
  isForgetting,
}: Readonly<{
  login: SavedBrowserLogin;
  onForget: (domain: string) => void;
  isForgetting: boolean;
}>) {
  const [faviconFailed, setFaviconFailed] = useState(false);
  const exp = expiresIn(login.expires_at);

  return (
    <div
      className={surfaceVariants({
        tone: "panel",
        size: "sm",
        className: "group flex items-center justify-between gap-3",
      })}
    >
      <div className="min-w-0">
        <div className="flex items-center gap-2">
          {faviconFailed ? (
            <GlobalIcon className="size-4 shrink-0 text-ink-faint" />
          ) : (
            <Image
              src={faviconUrl(login.domain, 64)}
              alt=""
              width={32}
              height={32}
              className="size-4 shrink-0 rounded-full object-cover"
              unoptimized
              onError={() => setFaviconFailed(true)}
            />
          )}
          <span className="truncate text-sm font-medium text-ink">
            {login.domain}
          </span>
          {login.source === IMPORT_SOURCE && <ImportedBadge login={login} />}
        </div>
        {exp && (
          <p
            className={`mt-0.5 text-xs ${exp.soon ? "text-warning" : "text-ink-faint"}`}
          >
            {exp.text}
          </p>
        )}
      </div>
      <GaiaButton
        size="sm"
        variant="ghost"
        className={`h-8 shrink-0 transition-opacity ${isForgetting ? "opacity-100" : "opacity-0 group-hover:opacity-100"}`}
        isPending={isForgetting}
        onPress={() => onForget(login.domain)}
      >
        {!isForgetting && <Delete02Icon className="size-4" />}
        Forget
      </GaiaButton>
    </div>
  );
}

export function SavedLogins() {
  const {
    logins,
    isLoading,
    error,
    refetch,
    forgetLogin,
    forgettingDomain,
    clearAllLogins,
    isClearingAll,
  } = useBrowserLogins();
  const { confirm, confirmationProps } = useConfirmation();
  const [query, setQuery] = useState("");
  const [connectOpen, setConnectOpen] = useState(false);
  const filtered = query.trim()
    ? logins.filter((l) => l.domain.includes(query.trim().toLowerCase()))
    : logins;

  const handleClearAll = async () => {
    const confirmed = await confirm({
      title: "Clear all saved logins",
      message: `Forget all ${logins.length} saved sites? GAIA will start fresh on each and need to sign in again where you'd logged in.`,
      confirmText: "Continue",
      cancelText: "Cancel",
      variant: "destructive",
    });
    if (!confirmed) return;

    const doubleConfirmed = await confirm({
      title: "This cannot be undone",
      message: "Really forget every saved site?",
      confirmText: "Forget everything",
      cancelText: "Keep them",
      variant: "destructive",
    });
    if (!doubleConfirmed) return;

    await clearAllLogins();
  };

  useEffect(() => {
    if (!connectOpen) return undefined;
    const id = setInterval(() => void refetch(), CONNECT_REFETCH_MS);
    return () => {
      clearInterval(id);
      // One settling fetch so a sync finished just before closing shows up.
      void refetch();
    };
  }, [connectOpen, refetch]);

  let body: ReactNode;
  if (isLoading) {
    body = (
      <div className="flex flex-col gap-2">
        <Skeleton className="h-14 w-full rounded-2xl" />
        <Skeleton className="h-14 w-full rounded-2xl" />
      </div>
    );
  } else if (error) {
    body = (
      <div
        className={surfaceVariants({
          tone: "panel",
          size: "lg",
          className:
            "flex flex-col items-center gap-3 text-center text-sm text-ink-muted",
        })}
      >
        <span>Couldn&apos;t load your saved sites.</span>
        <GaiaButton
          size="sm"
          variant="default-soft"
          onPress={() => void refetch()}
        >
          Retry
        </GaiaButton>
      </div>
    );
  } else if (logins.length === 0) {
    body = (
      <div
        className={surfaceVariants({
          tone: "panel",
          size: "lg",
          className:
            "flex flex-col items-center justify-center gap-3 text-center",
        })}
      >
        <div className="rounded-full bg-inset p-3">
          <GlobalIcon className="size-5 text-ink-faint" />
        </div>
        <p className="text-sm text-ink-muted">Nothing saved yet</p>
        <p className="truncate text-xs text-ink-faint">
          Import logins from your computer's browser to get started.
        </p>
        <GaiaButton
          size="sm"
          onPress={() => setConnectOpen(true)}
          variant="primary"
        >
          Import
        </GaiaButton>
      </div>
    );
  } else {
    body = (
      <ScrollShadow className="max-h-135">
        <div className="flex flex-col gap-2 pr-1">
          {filtered.length === 0 ? (
            <p className="py-6 text-center text-xs text-ink-faint">
              No saved sites match &ldquo;{query}&rdquo;.
            </p>
          ) : null}
          {filtered.map((login) => (
            <LoginRow
              key={login.domain}
              login={login}
              onForget={forgetLogin}
              isForgetting={forgettingDomain === login.domain}
            />
          ))}
        </div>
      </ScrollShadow>
    );
  }

  return (
    <section>
      <div className="mb-3 flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <h3 className="text-sm font-semibold text-ink">Saved sites</h3>
          <p className="mt-0.5 text-xs text-ink-faint">
            Encrypted session data GAIA keeps for sites it visits, so it stays
            signed in where you've logged in.
          </p>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {logins.length > 0 && (
            <SearchField
              aria-label="Search saved sites"
              value={query}
              onChange={setQuery}
              className={inputVariants({ size: "sm", className: "max-w-52" })}
            >
              <SearchField.Group>
                <Search01Icon className="size-4 text-ink-faint" />
                <SearchField.Input placeholder="Search saved sites…" />
                <SearchField.ClearButton />
              </SearchField.Group>
            </SearchField>
          )}
          <Dropdown>
            <GaiaButton
              isIconOnly
              aria-label="Saved sites actions"
              size="sm"
              variant="ghost"
            >
              <MoreVerticalIcon className="size-4" />
            </GaiaButton>
            <Dropdown.Popover placement="bottom end">
              <Dropdown.Menu
                aria-label="Saved sites actions"
                onAction={(key) => {
                  if (key === "import") setConnectOpen(true);
                  if (key === "refresh") void refetch();
                  if (key === "clear") void handleClearAll();
                }}
              >
                <Dropdown.Item id="import" textValue="Import from browser">
                  <DatabaseImportIcon className="size-4 text-ink-muted" />
                  Import from browser
                </Dropdown.Item>
                <Dropdown.Item id="refresh" textValue="Refresh">
                  <RefreshIcon className="size-4 text-ink-muted" />
                  Refresh
                </Dropdown.Item>
                <Dropdown.Item
                  id="clear"
                  textValue="Clear all"
                  variant="danger"
                  isDisabled={logins.length === 0 || isClearingAll}
                >
                  <Delete02Icon className="size-4" />
                  Clear all
                </Dropdown.Item>
              </Dropdown.Menu>
            </Dropdown.Popover>
          </Dropdown>
        </div>
      </div>

      {!isLoading && !error && logins.length > 0 && (
        <div className="mb-3">
          <ConnectBrowserBanner onConnect={() => setConnectOpen(true)} />
        </div>
      )}

      {body}

      <ConnectBrowserModal
        isOpen={connectOpen}
        onClose={() => setConnectOpen(false)}
      />
      <ConfirmationDialog {...confirmationProps} />
    </section>
  );
}
