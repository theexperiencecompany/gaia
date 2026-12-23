import { getWebIntegrationLogoPath } from "./integration-logos";
import { getToolIconConfig } from "./tool-icon-config";

/** GAIA's own marks, kept with the brand assets rather than the integration logos. */
const BRAND_LOGO_PATHS: Record<string, string> = {
  gaia: "/brand/gaia_logo.svg",
};

const FALLBACK_GLYPH = "ToolsIcon";

const LOGO_PLATE = {
  bgColor: "bg-zinc-700",
  bgColorRaw: "#3f3f46",
  iconColor: "text-zinc-200",
  iconColorRaw: "#e4e4e7",
};

/** What stands for a tool category or integration: a logo or a gaia-icons glyph, and its colours. */
export interface ToolIcon {
  /** A logo's address, absolute or a path on the website; null when a glyph is drawn. */
  src: string | null;
  /** The gaia-icons component to draw when there is no logo. */
  glyph: string;
  bgColor: string;
  bgColorRaw: string;
  iconColor: string;
  iconColorRaw: string;
}

const isRenderableSrc = (src: string): boolean =>
  /^(?:\/|https?:\/\/|data:image\/|blob:)/i.test(src.trim());

/** The website path of a category's logo, null for one drawn as a glyph. */
export function getToolLogoPath(category: string): string | null {
  const config = getToolIconConfig(category);
  if (!config?.isImage) return null;
  return (
    BRAND_LOGO_PATHS[config.icon] ?? getWebIntegrationLogoPath(config.icon)
  );
}

/** Pick a category's icon: the server's own logo, else ours, else a glyph; null for one nobody knows. */
export function resolveToolIcon(
  category: string,
  iconUrl?: string | null,
): ToolIcon | null {
  if (iconUrl && isRenderableSrc(iconUrl))
    return { ...LOGO_PLATE, src: iconUrl, glyph: FALLBACK_GLYPH };
  const config = getToolIconConfig(category);
  if (!config) return null;
  const { icon, isImage, bgColor, bgColorRaw, iconColor, iconColorRaw } =
    config;
  return {
    src: getToolLogoPath(category),
    glyph: isImage ? FALLBACK_GLYPH : icon,
    bgColor,
    bgColorRaw,
    iconColor,
    iconColorRaw,
  };
}
