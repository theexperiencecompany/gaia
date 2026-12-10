"use client";

import { Cancel01Icon, CheckmarkCircle02Icon } from "@icons";
import type { ReactNode } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import type { ActionItem } from "./fixtures";
import { ITEM_META } from "./itemMeta";

interface PageHeaderProps {
  title: string;
  subtitle: string;
  trailing?: ReactNode;
}

export function PageHeader({ title, subtitle, trailing }: PageHeaderProps) {
  return (
    <header className="flex items-end justify-between gap-4 px-1 pt-8 pb-5">
      <div className="min-w-0">
        <h1 className="text-balance text-2xl font-semibold tracking-tight text-zinc-50">
          {title}
        </h1>
        <p className="mt-1 text-sm text-zinc-500">{subtitle}</p>
      </div>
      {trailing}
    </header>
  );
}

export function AllClear() {
  return (
    <div className="flex flex-col items-center gap-3 rounded-3xl bg-zinc-900 px-6 py-14 text-center">
      <div className="flex size-12 items-center justify-center rounded-2xl bg-emerald-400/10">
        <CheckmarkCircle02Icon
          width={26}
          height={26}
          className="text-emerald-400"
        />
      </div>
      <p className="text-lg font-semibold tracking-tight text-zinc-50">
        All clear
      </p>
      <p className="max-w-64 text-balance text-sm text-zinc-500">
        Nothing else in this message needs you. You can close this tab.
      </p>
    </div>
  );
}

interface KindTileProps {
  kind: ActionItem["kind"];
}

export function KindTile({ kind }: KindTileProps) {
  const { Icon, tileClass } = ITEM_META[kind];
  return (
    <span
      className={`flex size-9 shrink-0 items-center justify-center rounded-xl ${tileClass}`}
    >
      <Icon width={18} height={18} />
    </span>
  );
}

interface ItemActionProps {
  item: ActionItem;
  onDismiss: (id: string) => void;
}

export function ItemDismissButton({ item, onDismiss }: ItemActionProps) {
  return (
    <GaiaButton
      size="sm"
      variant="ghost"
      tone="faint"
      onPress={() => onDismiss(item.id)}
    >
      <Cancel01Icon width={16} height={16} />
      Dismiss
    </GaiaButton>
  );
}

export function ItemTitleRow({ item, onDismiss }: ItemActionProps) {
  return (
    <div className="mb-3 flex items-center gap-3">
      <KindTile kind={item.kind} />
      <div className="min-w-0 flex-1">
        <p className="text-[11px] font-medium uppercase tracking-wide text-zinc-500">
          {ITEM_META[item.kind].label}
        </p>
        <p className="truncate text-sm font-medium text-zinc-100">
          {item.title}
        </p>
      </div>
      <ItemDismissButton item={item} onDismiss={onDismiss} />
    </div>
  );
}
