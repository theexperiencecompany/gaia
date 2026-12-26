import { ComputerIcon, PackageOpenIcon } from "@/components/icons";
import { getToolCategoryIcon } from "@/features/chat/utils/tool-icons";

interface IntegrationIconProps {
  integrationId: string;
  iconUrl?: string | null;
  size?: number;
  showBackground?: boolean;
  /** A device's server gets the computer, not the generic package. */
  category?: string;
}

export function IntegrationIcon({
  integrationId,
  iconUrl,
  size = 28,
  showBackground = false,
  category,
}: IntegrationIconProps) {
  const icon = getToolCategoryIcon(
    integrationId,
    { size, showBackground },
    iconUrl,
  );
  if (icon) return icon;
  const FallbackIcon = category === "device" ? ComputerIcon : PackageOpenIcon;
  return <FallbackIcon size={size} className="text-ink-muted" />;
}
