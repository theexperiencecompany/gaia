import type { TaskTemplateResponse } from "@shared/api/generated";
import { ImageResponse } from "next/og";
import type { NextRequest } from "next/server";
import { getIconPaths } from "@/config/iconPaths.generated";
import {
  getCategoryInitial,
  getOgIconPath,
  getToolIconConfig,
} from "@/config/toolIconConfig";
import { internalApiHeaders } from "@/lib/internalApiHeaders";
import {
  colors,
  createErrorResponse,
  createFallbackResponse,
  fonts,
  getApiBaseUrl,
  getBaseUrl,
  getGaiaTeamLogoUrl,
  getOgCompatibleAvatarUrl,
  loadFonts,
  OG_HEIGHT,
  OG_WIDTH,
  truncateText,
} from "../lib";

async function fetchTemplate(
  apiBaseUrl: string,
  slug: string,
): Promise<TaskTemplateResponse | null> {
  try {
    const response = await fetch(
      `${apiBaseUrl}/task-templates/${encodeURIComponent(slug)}`,
      { cache: "no-store", headers: internalApiHeaders() },
    );
    if (response.ok) return (await response.json()) as TaskTemplateResponse;
  } catch (e) {
    console.error("[OG Image] Fetch failed:", e);
  }
  return null;
}

interface ToolCategoryIconProps {
  category: string;
  index: number;
  total: number;
  siteBaseUrl: string;
}

function ToolCategoryIcon({
  category,
  index,
  total,
  siteBaseUrl,
}: ToolCategoryIconProps) {
  const iconConfig = getToolIconConfig(category.toLowerCase());
  const iconPath = getOgIconPath(category.toLowerCase());

  const rotation = total > 1 ? (index % 2 === 0 ? "8deg" : "-8deg") : "0deg";

  const tileStyle = {
    width: 100,
    height: 100,
    transform: `rotate(${rotation})`,
    marginLeft: index > 0 ? -6 : 0,
    zIndex: total - index,
  } as const;

  if (iconPath && iconConfig) {
    return (
      <div
        tw="flex items-center justify-center rounded-xl"
        style={{ ...tileStyle, backgroundColor: iconConfig.bgColorRaw }}
      >
        {/** biome-ignore lint/performance/noImgElement: og image */}
        <img
          alt="Icon"
          src={`${siteBaseUrl}${iconPath}`}
          width={80}
          height={80}
          style={{ objectFit: "contain" }}
        />
      </div>
    );
  }

  const fallbackConfig = iconConfig || {
    bgColorRaw: "rgba(113, 113, 122, 0.2)",
    iconColorRaw: "#a1a1aa",
  };

  // Check if we have SVG paths for this category from generated file
  const iconPathData = iconConfig?.icon ? getIconPaths(iconConfig.icon) : null;

  return (
    <div
      tw="flex items-center justify-center rounded-xl"
      style={{ ...tileStyle, backgroundColor: fallbackConfig.bgColorRaw }}
    >
      {iconPathData ? (
        <svg
          width="56"
          height="56"
          viewBox={iconPathData.viewBox}
          fill={fallbackConfig.iconColorRaw}
          role="img"
          aria-label={category}
        >
          {iconPathData.paths.map((d, i) => (
            // biome-ignore lint/suspicious/noArrayIndexKey: SVG paths are static and won't reorder
            <path key={`${category}-path-${i}`} d={d} />
          ))}
        </svg>
      ) : (
        <span
          tw="text-2xl font-semibold"
          style={{ color: fallbackConfig.iconColorRaw }}
        >
          {getCategoryInitial(category)}
        </span>
      )}
    </div>
  );
}

export async function GET(request: NextRequest) {
  try {
    const { searchParams } = new URL(request.url);
    const slug = searchParams.get("slug");

    if (!slug) {
      return createFallbackResponse("GAIA Workflows");
    }

    const apiBaseUrl = getApiBaseUrl();
    const siteBaseUrl = getBaseUrl(request.url);

    const template = await fetchTemplate(apiBaseUrl, slug);

    const title = template?.title || "GAIA Workflow";
    const description = template?.summary || "Automate your tasks with AI";

    // One of GAIA's own has no author.
    const author = template?.author;
    const isByGaia = !author;
    const creatorName = author?.name ?? "GAIA Team";
    const creatorAvatar = author
      ? getOgCompatibleAvatarUrl(author.picture)
      : getGaiaTeamLogoUrl(siteBaseUrl);

    const toolCategories = (template?.apps ?? [])
      .map((app) => app.id)
      .slice(0, 7);

    const truncatedDesc = truncateText(description, 500);

    const loadedFonts = await loadFonts(title, `${title}${truncatedDesc}`);

    return new ImageResponse(
      <div
        tw="flex flex-col w-full h-full relative"
        style={{ fontFamily: fonts.sans }}
      >
        <div
          tw="absolute inset-0"
          style={{
            background:
              "linear-gradient(180deg, rgba(9,9,11,0.1) 0%, rgba(9,9,11,0.3) 50%, rgba(9,9,11,0.5) 100%)",
          }}
        />

        <div tw="flex flex-col flex-1 relative" style={{ zIndex: 10 }}>
          <div
            tw="flex flex-col flex-1 p-14"
            style={{
              backgroundColor: "#18181b",
            }}
          >
            <div tw="flex items-center mb-6" style={{ marginLeft: -6 }}>
              {toolCategories.map((category, index) => (
                <ToolCategoryIcon
                  key={category}
                  category={category}
                  index={index}
                  total={toolCategories.length}
                  siteBaseUrl={siteBaseUrl}
                />
              ))}
              {toolCategories.length === 0 && (
                <div
                  tw="flex items-center justify-center rounded-xl"
                  style={{
                    width: 100,
                    height: 100,
                    backgroundColor: colors.border,
                  }}
                >
                  <span tw="text-2xl font-semibold text-zinc-400">W</span>
                </div>
              )}
            </div>

            <div
              tw="text-white mb-3"
              style={{
                fontSize: 80,
                fontWeight: 500,
                lineHeight: 1.15,
                fontFamily: fonts.serif,
              }}
            >
              {title}
            </div>

            <div
              tw="flex-1 mb-6"
              style={{
                fontSize: 28,
                color: colors.mutedLight,
                lineHeight: 1.5,
              }}
            >
              {truncatedDesc}
            </div>

            <div tw="flex items-center justify-between">
              <div tw="flex items-center">
                {creatorAvatar ? (
                  // biome-ignore lint/performance/noImgElement: og image
                  <img
                    src={creatorAvatar}
                    alt="Creator Avatar"
                    width={40}
                    height={40}
                    tw={`${!isByGaia ? "rounded-full" : ""} `}
                    style={{
                      objectFit: !isByGaia ? "cover" : "contain",
                    }}
                  />
                ) : (
                  <div
                    tw="flex items-center justify-center rounded-full text-lg font-semibold"
                    style={{
                      width: 40,
                      height: 40,
                      backgroundColor: colors.border,
                      color: colors.mutedLight,
                    }}
                  >
                    {creatorName.charAt(0).toUpperCase()}
                  </div>
                )}
                <span tw="ml-3 text-xl" style={{ color: colors.mutedLight }}>
                  by {creatorName}
                </span>
              </div>
            </div>
          </div>
        </div>
      </div>,
      {
        width: OG_WIDTH,
        height: OG_HEIGHT,
        fonts: loadedFonts.length > 0 ? loadedFonts : undefined,
      },
    );
  } catch (e: unknown) {
    console.error("OG Image generation failed:", e);
    return createErrorResponse();
  }
}
