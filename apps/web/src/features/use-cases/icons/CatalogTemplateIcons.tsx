"use client";

import { TASK_ICON_MAP } from "@/features/tasks/icons/taskIconCatalog";
import {
  CustomIconTile,
  StepCategoryIcons,
  type StepCategoryIconsProps,
} from "@/features/use-cases/icons/TemplateIconParts";

/** A custom icon resolved from the full client catalog; loaded only where no server parent rendered it. */
export default function CatalogTemplateIcons({
  icon,
  iconColor,
  ...categoryProps
}: StepCategoryIconsProps & { icon: string; iconColor?: string | null }) {
  const def = TASK_ICON_MAP.get(icon);
  if (!def) return <StepCategoryIcons {...categoryProps} />;
  return (
    <CustomIconTile
      iconElement={
        <def.Icon
          size={categoryProps.iconSize}
          className={iconColor ? "text-picked" : undefined}
          style={{ "--picked": iconColor ?? undefined }}
        />
      }
      iconColor={iconColor}
      className={categoryProps.className}
      showBackground={categoryProps.showBackground}
    />
  );
}
