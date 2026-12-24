"use client";

import dynamic from "next/dynamic";
import type { ImageProps } from "next/image";
import { useTemplateIconElement } from "@/features/use-cases/icons/TemplateIconElements";
import {
  CustomIconTile,
  StepCategoryIcons,
} from "@/features/use-cases/icons/TemplateIconParts";

// The 178-icon catalog (~120 KB gzip) loads only for a custom icon no server parent rendered.
const CatalogTemplateIcons = dynamic(
  () => import("@/features/use-cases/icons/CatalogTemplateIcons"),
);

interface TemplateIconsProps {
  steps: Array<{ category: string }>;
  /** User-chosen icon slug — rendered in place of the step-category icons when set */
  icon?: string | null;
  /** Hex color for the user-chosen icon */
  iconColor?: string | null;
  iconSize?: number;
  maxIcons?: number;
  className?: string;
  spacing?: string;
  showBackground?: boolean;
  /** Eager for icons that open in the first viewport. */
  loading?: ImageProps["loading"];
}

/**
 * Displays workflow step category icons with rotated styling.
 * Reusable across UnifiedWorkflowCard and WorkflowsSidebar.
 */
export default function TemplateIcons({
  steps,
  icon,
  iconColor,
  iconSize = 25,
  maxIcons = 3,
  className = "",
  spacing = "-space-x-1.5 ",
  showBackground = true,
  loading,
}: Readonly<TemplateIconsProps>) {
  const serverIcon = useTemplateIconElement(icon, iconColor, iconSize);
  const categoryProps = {
    steps,
    iconSize,
    maxIcons,
    className,
    spacing,
    showBackground,
    loading,
  };

  // An explicit icon always wins over step-category icons: gating it on "no
  // integrations" made rendering depend on the auth-gated catalog, flipping icons
  // the moment /integrations/me resolved and behaving differently from the slug page.
  if (serverIcon) {
    return (
      <CustomIconTile
        iconElement={serverIcon}
        iconColor={iconColor}
        className={className}
        showBackground={showBackground}
      />
    );
  }
  if (icon) {
    return (
      <CatalogTemplateIcons
        icon={icon}
        iconColor={iconColor}
        {...categoryProps}
      />
    );
  }
  return <StepCategoryIcons {...categoryProps} />;
}
