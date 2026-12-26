import { ImageResponse } from "next/og";
import type { ReactNode } from "react";
import type { GaiaPose } from "@/config/gaiaPoses";
import { getIconPaths } from "@/config/iconPaths.generated";
import { getOgIconPath, getToolIconConfig } from "@/config/toolIconConfig";
import {
  fetchImageAsBase64,
  getBaseUrl,
  loadGoogleFont,
  OG_HEIGHT,
  OG_WIDTH,
  truncateText,
} from "./lib";

const TITLE_MAX_LENGTH = 90;
const SUBTITLE_MAX_LENGTH = 110;
const TEXT_WIDTH = 620;

/** The largest size at which a title of this length stays within four lines. */
function titleSize(title: string): number {
  if (title.length <= 12) return 100;
  if (title.length <= 28) return 78;
  if (title.length <= 48) return 62;
  return 50;
}

async function loadTitleFont(baseUrl: string): Promise<ArrayBuffer> {
  const response = await fetch(`${baseUrl}/og/gaia-soft.ttf`);
  if (!response.ok) {
    throw new Error(`failed to load the title font (${response.status})`);
  }
  return response.arrayBuffer();
}

/** One of the site's own pictures, as the data URI the card draws. */
async function loadPicture(baseUrl: string, path: string): Promise<string> {
  const picture = await fetchImageAsBase64(`${baseUrl}${path}`);
  if (!picture) throw new Error(`failed to load ${path}`);
  return picture;
}

interface CardProps {
  title: string;
  pose: GaiaPose;
  subtitle?: string;
  /** App icons over the title. */
  icons?: ReactNode[];
  headers?: HeadersInit;
}

/** A link preview: the logo and title on the left, GAIA on the right. */
export async function cardResponse(
  requestUrl: string,
  { title: fullTitle, pose, subtitle, icons, headers }: Readonly<CardProps>,
): Promise<ImageResponse> {
  const baseUrl = getBaseUrl(requestUrl);
  const title = truncateText(fullTitle, TITLE_MAX_LENGTH);
  const line = subtitle && truncateText(subtitle, SUBTITLE_MAX_LENGTH);
  const [titleFont, logo, gaia, lineFont] = await Promise.all([
    loadTitleFont(baseUrl),
    loadPicture(baseUrl, "/og/logo.png"),
    loadPicture(baseUrl, `/og/${pose}.png`),
    line ? loadGoogleFont("Inter:wght@400", line) : null,
  ]);

  return new ImageResponse(
    <div
      style={{
        width: "100%",
        height: "100%",
        display: "flex",
        justifyContent: "space-between",
        alignItems: "center",
        padding: "62px 56px 62px 64px",
        backgroundColor: "#ffffff",
        color: "#2b2a27",
      }}
    >
      <div
        style={{
          width: TEXT_WIDTH,
          height: "100%",
          display: "flex",
          flexDirection: "column",
          justifyContent: "space-between",
        }}
      >
        {/* biome-ignore lint/performance/noImgElement: Satori renders plain img, not next/image */}
        <img src={logo} alt="" width={130} height={38} />
        <div style={{ display: "flex", flexDirection: "column" }}>
          {icons?.some(Boolean) && (
            <div style={{ display: "flex", gap: 14, marginBottom: 28 }}>
              {icons}
            </div>
          )}
          <div
            style={{
              display: "flex",
              fontFamily: "GAIA Soft",
              fontSize: titleSize(title),
              fontWeight: 600,
              lineHeight: 1.1,
              letterSpacing: "-0.02em",
              textWrap: "balance",
            }}
          >
            {title}
          </div>
          {line && (
            <div
              style={{
                display: "flex",
                marginTop: 16,
                fontFamily: "Inter",
                fontSize: 30,
                lineHeight: 1.35,
                color: "#6f6c66",
              }}
            >
              {line}
            </div>
          )}
        </div>
      </div>
      {/* biome-ignore lint/performance/noImgElement: Satori renders plain img, not next/image */}
      <img
        src={gaia}
        alt=""
        width={440}
        height={440}
        style={{ objectFit: "contain" }}
      />
    </div>,
    {
      width: OG_WIDTH,
      height: OG_HEIGHT,
      headers,
      fonts: [
        { name: "GAIA Soft", data: titleFont, weight: 600, style: "normal" },
        ...(lineFont
          ? [
              {
                name: "Inter",
                data: lineFont,
                weight: 400 as const,
                style: "normal" as const,
              },
            ]
          : []),
      ],
    },
  );
}

const ICON_SIZE = 76;
const GLYPH_COLOR = "#6f6c66";

/**
 * An app's icon for over the title, or null for one without a picture Satori can draw.
 *
 * iconUrl is the app's own picture, for an app GAIA has no icon for.
 */
export async function loadAppIcon(
  baseUrl: string,
  id: string,
  iconUrl?: string | null,
): Promise<ReactNode> {
  const logoPath = getOgIconPath(id);
  const config = getToolIconConfig(id);
  const glyph = config?.icon ? getIconPaths(config.icon) : null;
  let src: string | null = null;
  // Some logos live on another site, which may not answer; the card is worth drawing without one.
  if (logoPath && URL.canParse(logoPath))
    src = await fetchImageAsBase64(logoPath);
  else if (logoPath) src = await loadPicture(baseUrl, logoPath);
  else if (!glyph && iconUrl) src = await fetchImageAsBase64(iconUrl);
  if (!src && !glyph) return null;

  return (
    <div
      key={id}
      style={{
        width: ICON_SIZE,
        height: ICON_SIZE,
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        borderRadius: 20,
        backgroundColor: "#f4f3f0",
      }}
    >
      {src ? (
        // biome-ignore lint/performance/noImgElement: Satori renders plain img, not next/image
        <img
          src={src}
          alt=""
          width={48}
          height={48}
          style={{ objectFit: "contain" }}
        />
      ) : (
        <svg
          width="44"
          height="44"
          viewBox={glyph?.viewBox}
          fill={config?.iconColorRaw ?? GLYPH_COLOR}
          aria-hidden="true"
        >
          {glyph?.paths.map((shape) => (
            <path
              key={shape.d}
              d={shape.d}
              fillRule={shape.evenOdd ? "evenodd" : undefined}
            />
          ))}
        </svg>
      )}
    </div>
  );
}
