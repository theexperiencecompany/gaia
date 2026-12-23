/** The web's drawing of a tool's icon; which one it is comes from the shared resolveToolIcon. */

import {
  AiWebBrowsingIcon,
  AlarmClockIcon,
  AppStoreIcon,
  BodyPartMuscleIcon,
  BookBookmark02Icon,
  BookOpen01Icon,
  Brain02Icon,
  Camera01Icon,
  CancelCircleHalfDotIcon,
  CheckListIcon,
  CheckmarkCircle02Icon,
  ClipboardIcon,
  Clock04Icon,
  ComputerIcon,
  ComputerTerminal01Icon,
  ConnectIcon,
  Copy01Icon,
  CreditCardIcon,
  FileEmpty02Icon,
  FolderFileStorageIcon,
  Globe02Icon,
  Image02Icon,
  InformationCircleIcon,
  NotificationIcon,
  PackageOpenIcon,
  PuzzleIcon,
  ShieldIcon,
  SourceCodeCircleIcon,
  SquareArrowUpRight02Icon,
  Target02Icon,
  TaskDailyIcon,
  ToolsIcon,
  UserAccountIcon,
  WindowsNewIcon,
  WorkflowCircle06Icon,
  ZapIcon,
} from "@icons";
import { resolveToolIcon } from "@shared/icons";
import type { ImageProps } from "next/image";
import { AutoInvertIcon } from "./AutoInvertIcon";

interface IconProps {
  size?: number;
  width?: number;
  height?: number;
  strokeWidth?: number;
  className?: string;
  showBackground?: boolean;
  iconOnly?: boolean; // When true, renders just the icon without background wrapper
  pulsating?: boolean; // When true, animates the background with a pulsating effect
  /** Eager for an image icon that opens in the first viewport. */
  loading?: ImageProps["loading"];
}

/** Map icon component names to actual React components */
const iconComponentMap: Record<string, React.ComponentType<IconProps>> = {
  AiWebBrowsingIcon,
  CheckListIcon,
  Clock04Icon,
  CheckmarkCircle02Icon,
  ClipboardIcon,
  CancelCircleHalfDotIcon,
  AlarmClockIcon,
  AppStoreIcon,
  BookBookmark02Icon,
  BookOpen01Icon,
  Camera01Icon,
  ComputerIcon,
  Copy01Icon,
  CreditCardIcon,
  Globe02Icon,
  PuzzleIcon,
  WindowsNewIcon,
  FileEmpty02Icon,
  SourceCodeCircleIcon,
  Brain02Icon,
  Image02Icon,
  Target02Icon,
  NotificationIcon,
  InformationCircleIcon,
  ToolsIcon,
  UserAccountIcon,
  ConnectIcon,
  SquareArrowUpRight02Icon,
  PackageOpenIcon,
  ComputerTerminal01Icon,
  FolderFileStorageIcon,
  BodyPartMuscleIcon,
  WorkflowCircle06Icon,
  TaskDailyIcon,
  ZapIcon,
  ShieldIcon,
};

export const getToolCategoryIcon = (
  category: string,
  {
    size = 16,
    width = 20,
    height = 20,
    strokeWidth = 0,
    className,
    showBackground = true,
    iconOnly = false,
    pulsating = false,
    loading,
  }: IconProps = {},
  iconUrl?: string | null,
) => {
  const icon = resolveToolIcon(category, iconUrl);
  if (!icon) return null;

  const Glyph = iconComponentMap[icon.glyph] ?? ToolsIcon;
  const iconElement = icon.src ? (
    <AutoInvertIcon
      alt={`${category} Icon`}
      size={size}
      width={width}
      height={height}
      className={className}
      src={icon.src}
      loading={loading}
    />
  ) : (
    <Glyph
      size={size}
      width={width}
      height={height}
      strokeWidth={strokeWidth}
      className={className || icon.iconColor}
    />
  );

  // iconOnly drops a logo's plate where space is tight (loading messages).
  if (!showBackground || (iconOnly && icon.src)) return iconElement;
  return (
    <div className="relative rounded-lg p-1">
      <div
        className={`absolute inset-0 rounded-lg ${icon.bgColor} ${
          pulsating ? "animate-pulse" : ""
        }`}
      />
      <div className="relative">{iconElement}</div>
    </div>
  );
};
