import { Alert02Icon, Link01Icon, Mail01Icon } from "@icons";
import type { ComponentType, SVGProps } from "react";
import type { ActionItemKind } from "./fixtures";

interface ItemMeta {
  label: string;
  Icon: ComponentType<SVGProps<SVGSVGElement>>;
  tileClass: string;
}

export const ITEM_META: Record<ActionItemKind, ItemMeta> = {
  draft: {
    label: "Reply draft",
    Icon: Mail01Icon,
    tileClass: "bg-accent/10 text-accent",
  },
  approval: {
    label: "Needs your approval",
    Icon: Alert02Icon,
    tileClass: "bg-amber-400/10 text-amber-400",
  },
  reconnect: {
    label: "Reconnect",
    Icon: Link01Icon,
    tileClass: "bg-zinc-700/60 text-zinc-300",
  },
};

export function countThings(count: number): string {
  return count === 1 ? "1 thing" : `${count} things`;
}
