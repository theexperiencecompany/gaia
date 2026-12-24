import type { ReactNode } from "react";
import { TASK_ICON_MAP } from "@/features/tasks/icons/taskIconCatalog";
import {
  TEMPLATE_CARD_ICON_SIZE,
  taskIconKey,
} from "@/features/tasks/icons/taskIconStyle";
import type { TemplateIconElements } from "@/features/use-cases/icons/TemplateIconElements";

/** One catalog icon rendered on the server; undefined for a slug the catalog does not have. */
export function templateIconElement(
  icon: string | null | undefined,
  iconColor: string | null | undefined,
  size: number,
): ReactNode | undefined {
  const def = icon ? TASK_ICON_MAP.get(icon) : undefined;
  if (!def) return undefined;
  return (
    <def.Icon
      size={size}
      className={iconColor ? "text-picked" : undefined}
      style={{ "--picked": iconColor ?? undefined }}
    />
  );
}

/** Render, on the server, the catalog icons these templates use, so the client never loads the catalog. */
export function templateIconElements(
  templates: ReadonlyArray<{
    readonly icon?: string | null;
    readonly icon_color?: string | null;
  }>,
  size: number = TEMPLATE_CARD_ICON_SIZE,
): TemplateIconElements {
  const elements: Record<string, ReactNode> = {};
  for (const { icon, icon_color } of templates) {
    if (!icon) continue;
    const key = taskIconKey(icon, icon_color);
    if (key in elements) continue;
    const element = templateIconElement(icon, icon_color, size);
    if (element) elements[key] = element;
  }
  return { size, elements };
}
