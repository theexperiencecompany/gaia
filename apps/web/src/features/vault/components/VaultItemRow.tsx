"use client";

import { Chip, CloseButton, Dropdown } from "@heroui/react";
import { Delete02Icon, MoreVerticalIcon, PencilEdit02Icon } from "@icons";
import type { VaultItemResponse } from "@shared/api/generated";
import { formatRelativeDate } from "@shared/utils";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { TruncatedText } from "@/components/shared/TruncatedText";
import { toneVariants } from "@/components/shared/tone";

import { VaultMark } from "./VaultMark";

const MARK_SIZE = 20;

interface VaultItemRowProps {
  item: VaultItemResponse;
  /** The kind's name, as the API's kind specs say it. */
  kindLabel: string;
  onEdit: (item: VaultItemResponse) => void;
  onDelete: (item: VaultItemResponse) => void;
  onRevoke: (grantId: number) => void;
  revokingId: number | null;
}

/** One item: what it is, where it is used, when GAIA last used it, and the places it may go unasked. */
export function VaultItemRow({
  item,
  kindLabel,
  onEdit,
  onDelete,
  onRevoke,
  revokingId,
}: VaultItemRowProps) {
  const sites = item.hosts.join(", ");
  const where = !item.hosts.length
    ? "No site"
    : item.include_subdomains
      ? `${sites} and subdomains`
      : sites;
  const used = item.last_used_at
    ? `used ${formatRelativeDate(item.last_used_at)}`
    : "not used yet";
  return (
    <div className="flex items-start gap-3 rounded-2xl bg-zinc-800/40 p-3">
      <div className="flex size-8 shrink-0 items-center justify-center rounded-xl bg-zinc-900">
        <VaultMark
          site={item.hosts[0] ?? null}
          iconUrl={null}
          size={MARK_SIZE}
        />
      </div>
      <div className="flex min-w-0 flex-1 flex-col gap-1">
        <div className="flex min-w-0 items-center gap-2">
          <TruncatedText className="text-sm font-medium text-zinc-100">
            {item.name}
          </TruncatedText>
          <Chip
            size="sm"
            variant="secondary"
            className={toneVariants({ tone: "dim" })}
          >
            <Chip.Label>{kindLabel}</Chip.Label>
          </Chip>
        </div>
        <TruncatedText className="text-xs text-zinc-500">{`${where}, ${used}`}</TruncatedText>
        {item.grants.length > 0 && (
          <div className="flex flex-wrap items-center gap-1.5 pt-1">
            <span className="text-xs text-zinc-500">
              Allowed without asking:
            </span>
            {item.grants.map((grant) => (
              <Chip key={grant.id} size="sm" variant="soft">
                <Chip.Label>{grant.host}</Chip.Label>
                <CloseButton
                  aria-label={`Ask again before using ${item.name} on ${grant.host}`}
                  isDisabled={revokingId === grant.id}
                  onPress={() => onRevoke(grant.id)}
                />
              </Chip>
            ))}
          </div>
        )}
      </div>
      <Dropdown>
        <GaiaButton
          isIconOnly
          aria-label={`${item.name} actions`}
          size="sm"
          variant="ghost"
        >
          <MoreVerticalIcon className="size-4" />
        </GaiaButton>
        <Dropdown.Popover placement="bottom end">
          <Dropdown.Menu
            aria-label={`${item.name} actions`}
            onAction={(key) => (key === "edit" ? onEdit(item) : onDelete(item))}
          >
            <Dropdown.Item id="edit" textValue="Rename or replace">
              <PencilEdit02Icon className="size-4 text-zinc-400" />
              Rename or replace
            </Dropdown.Item>
            <Dropdown.Item id="delete" textValue="Delete" variant="danger">
              <Delete02Icon className="size-4" />
              Delete
            </Dropdown.Item>
          </Dropdown.Menu>
        </Dropdown.Popover>
      </Dropdown>
    </div>
  );
}
