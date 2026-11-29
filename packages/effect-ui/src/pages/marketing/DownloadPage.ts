import type { View } from "@effect/ui";
import { Component, Query, UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Effect, Schema } from "effect";
import { AsyncResult } from "effect/reactivity";
import { Api, ApiError } from "../../services/Api";
import { UtilityIcon } from "./utilityIcons";

/**
 * `/download`, ported 1:1 from
 * `apps/web/src/features/download/components/DownloadPage.tsx`,
 * `usePlatformDetection.ts`, `ProgressiveImage.tsx` and
 * `GetStartedButton.tsx`.
 *
 * The page asks the browser which desktop it runs on and asks
 * `GET /desktop/releases/latest` which binaries exist; the React page does the
 * same through `useSyncExternalStore` and `usePlatformDetection`'s fetch. The
 * Effect page keeps both: `init` reads the same navigator signals and the
 * release is a query, so the resting frame is the same settled buttons on the
 * same release.
 *
 * `next/image` is replaced by plain `<img>` at the same `src`, `width`,
 * `height`, `sizes` and class, and `next/link` by the `<a href>` it renders.
 * `ProgressiveImage`'s second png layer paints the same picture; both layers
 * are kept at their settled `opacity-100` so the DOM and paint order hold.
 *
 * The gaps, all in the route report:
 * - The architecture dropdown is painted, not openable: its trigger keeps the
 *   resting button box, and there is no menu to select the other arch from.
 *   A noticed platform still selects its own arch, as in React.
 * - The download analytics events (`navigation:cta_clicked`,
 *   `cta:get_started_clicked`) are React-only.
 * - `Gaia`'s install links open in a new tab; the download links keep their
 *   `download_url` exactly.
 */

// ---------------------------------------------------------------------------
// Release query
// ---------------------------------------------------------------------------

const DesktopReleaseAsset = Schema.Struct({
  name: Schema.String,
  download_url: Schema.String,
  size: Schema.Number,
  content_type: Schema.optionalKey(Schema.NullOr(Schema.String)),
});

const DesktopRelease = Schema.Struct({
  assets: Schema.Array(DesktopReleaseAsset),
  html_url: Schema.String,
  name: Schema.optionalKey(Schema.NullOr(Schema.String)),
  published_at: Schema.optionalKey(Schema.NullOr(Schema.String)),
  tag: Schema.String,
});

export type DesktopRelease = typeof DesktopRelease.Type;

class GetLatestDesktopRelease extends Query.Service<GetLatestDesktopRelease>()(
  "Marketing/GetLatestDesktopRelease",
  {
    success: DesktopRelease,
    error: ApiError,
    // The React hook fetches once per mount and never refetches.
    staleTime: "Infinity",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return () =>
        api.request(
          "/desktop/releases/latest",
          { method: "GET" },
          DesktopRelease,
        );
    }),
  );
}

// ---------------------------------------------------------------------------
// Platform detection (copied from usePlatformDetection.ts)
// ---------------------------------------------------------------------------

export type DesktopOS = "mac" | "windows" | "linux";
export type DesktopArch = "x64" | "arm64";

export type Platform =
  | "mac-arm"
  | "mac-intel"
  | "windows"
  | "linux"
  | "ios"
  | "android"
  | "unknown";

const DESKTOP_OSES: readonly DesktopOS[] = ["mac", "windows", "linux"];

const GITHUB_RELEASES_BASE =
  "https://github.com/theexperiencecompany/gaia/releases";

const DESKTOP_ASSET_NAMES: Record<DesktopOS, Record<DesktopArch, string>> = {
  mac: { x64: "GAIA-x64.dmg", arm64: "GAIA-arm64.dmg" },
  windows: { x64: "GAIA-x64.exe", arm64: "GAIA-arm64.exe" },
  linux: { x64: "GAIA-x86_64.AppImage", arm64: "GAIA-arm64.AppImage" },
};

const DESKTOP_VARIANT_META: Record<
  DesktopOS,
  Record<DesktopArch, { label: string; description: string }>
> = {
  mac: {
    x64: { label: "Intel", description: "For Macs with an Intel processor" },
    arm64: {
      label: "Apple Silicon",
      description: "For Macs with M1, M2, M3, or M4 chips",
    },
  },
  windows: {
    x64: { label: "x64", description: "For 64-bit Intel or AMD processors" },
    arm64: { label: "ARM64", description: "For Windows on ARM devices" },
  },
  linux: {
    x64: { label: "x64", description: "For 64-bit Intel or AMD processors" },
    arm64: { label: "ARM64", description: "For 64-bit ARM processors" },
  },
};

const OS_META: Record<DesktopOS, { name: string; icon: string }> = {
  mac: { name: "macOS", icon: "/images/icons/apple.svg" },
  windows: { name: "Windows", icon: "/images/icons/windows.svg" },
  linux: { name: "Linux", icon: "/images/icons/linux.svg" },
};

/** `getImageDimensions` for the three OS icons; the rendered box is 16px. */
const OS_ICON_SIZE: Record<DesktopOS, { width: number; height: number }> = {
  mac: { width: 842, height: 1000 },
  windows: { width: 88, height: 88 },
  linux: { width: 28, height: 32 },
};

const APPLE_ICON = { width: 842, height: 1000 };
const GOOGLE_PLAY_ICON = { width: 29, height: 32 };

export interface DesktopVariant {
  readonly os: DesktopOS;
  readonly arch: DesktopArch;
  readonly label: string;
  readonly description: string;
  readonly downloadUrl: string | null;
}

const resolveAssetUrl = (
  release: DesktopRelease | null,
  assetName: string,
): string | null =>
  release === null
    ? null
    : (release.assets.find((asset) => asset.name === assetName)?.download_url ??
      null);

const buildDesktopDownloads = (
  release: DesktopRelease | null,
): Record<DesktopOS, DesktopVariant[]> => {
  const forOs = (os: DesktopOS): DesktopVariant[] =>
    (["x64", "arm64"] as const).map((arch) => ({
      os,
      arch,
      label: DESKTOP_VARIANT_META[os][arch].label,
      description: DESKTOP_VARIANT_META[os][arch].description,
      downloadUrl: resolveAssetUrl(release, DESKTOP_ASSET_NAMES[os][arch]),
    }));

  return {
    mac: forOs("mac"),
    windows: forOs("windows"),
    linux: forOs("linux"),
  };
};

/** `detectPlatform`, unchanged; it reads the browser it runs in. */
export function detectPlatform(): Platform {
  if (typeof window === "undefined" || typeof navigator === "undefined") {
    return "unknown";
  }

  const userAgent = navigator.userAgent.toLowerCase();
  const platform = navigator.platform?.toLowerCase() || "";

  if (/iphone|ipad|ipod/.test(userAgent)) return "ios";
  if (/android/.test(userAgent)) return "android";

  if (platform.includes("mac") || /macintosh|mac os x/.test(userAgent)) {
    const isArmMac =
      ((navigator as Navigator & { userAgentData?: { platform?: string } })
        .userAgentData?.platform === "macOS" &&
        /arm|aarch64/.test(userAgent)) ||
      (window.devicePixelRatio >= 2 && window.screen.width >= 1280);
    return isArmMac ? "mac-arm" : "mac-intel";
  }

  if (platform.includes("win") || /windows/.test(userAgent)) return "windows";
  if (platform.includes("linux") || /linux/.test(userAgent)) return "linux";

  return "unknown";
}

const detectedDesktopOf = (
  platform: Platform,
): { os: DesktopOS; arch: DesktopArch } | null => {
  switch (platform) {
    case "mac-arm":
      return { os: "mac", arch: "arm64" };
    case "mac-intel":
      return { os: "mac", arch: "x64" };
    case "windows":
      return { os: "windows", arch: "x64" };
    case "linux":
      return { os: "linux", arch: "x64" };
    default:
      return null;
  }
};

// ---------------------------------------------------------------------------
// Model
// ---------------------------------------------------------------------------

const DownloadModel = Schema.Struct({
  platform: Schema.Literals([
    "mac-arm",
    "mac-intel",
    "windows",
    "linux",
    "ios",
    "android",
    "unknown",
  ]),
  archOverride: Schema.NullOr(Schema.Literals(["x64", "arm64"])),
});

export type DownloadModel = typeof DownloadModel.Type;

/** The page has one painted control; the branch keeps `update` total. */
export const DownloadMessage = UiSchema.TaggedEnum({
  NothingChanged: {},
});

type DownloadH = H<typeof DownloadMessage.Type>;

/** What this page's view helpers return. */
type DownloadContent = View.Content<typeof DownloadMessage.Type, never>;

// ---------------------------------------------------------------------------
// HeroUI classes
// ---------------------------------------------------------------------------

const BUTTON_BASE =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2";

// `button({ size: "md" })`: the desktop buttons' default variant and colour.
const BUTTON_SOLID =
  `${BUTTON_BASE} px-4 min-w-20 h-10 text-small gap-2 rounded-medium [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none bg-default text-default-foreground data-[hover=true]:opacity-hover`;
const BUTTON_FLAT =
  `${BUTTON_BASE} px-4 min-w-20 h-10 text-small gap-2 rounded-medium [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none bg-default/40 text-default-700 data-[hover=true]:opacity-hover`;
const BUTTON_FLAT_DISABLED =
  `${BUTTON_BASE} px-4 min-w-20 h-10 text-small gap-2 rounded-medium opacity-disabled pointer-events-none [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none bg-default/40 text-default-700 data-[hover=true]:opacity-hover`;
const BUTTON_SOLID_ICON =
  `${BUTTON_BASE} text-small gap-2 rounded-medium px-0 !gap-0 transition-transform-colors-opacity motion-reduce:transition-none bg-default text-default-foreground min-w-10 w-10 h-10 data-[hover=true]:opacity-hover`;
const BUTTON_FLAT_ICON =
  `${BUTTON_BASE} text-small gap-2 rounded-medium px-0 !gap-0 transition-transform-colors-opacity motion-reduce:transition-none bg-default/40 text-default-700 min-w-10 w-10 h-10 data-[hover=true]:opacity-hover`;
// A `ButtonGroup` child carries HeroUI's in-group radius neutraliser.
const BUTTON_IN_GROUP = "[&:not(:first-child):not(:last-child)]:rounded-none";

// `chip({ variant: "flat", color: "success" | "warning" })`, size md.
const CHIP_SUCCESS =
  "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-1 h-7 text-small rounded-full bg-success/20 text-success-700 dark:text-success";
const CHIP_WARNING =
  "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-1 h-7 text-small rounded-full bg-warning/20 text-warning-700 dark:text-warning";
const CHIP_CONTENT = "flex-1 text-inherit font-normal px-2";

// `RaisedButton` with `color="#00bbff"`, size default, and `GetStartedButton`'s
// call-site classes; computed from the cva base and merged with `cn`.
const CTA_BUTTON =
  "inline-flex items-center justify-center overflow-hidden dark:bg-zinc-500 dark:text-white whitespace-nowrap text-sm font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50 relative bg-primary text-primary-foreground border border-primary/50 shadow-md before:absolute before:inset-0 before:border-t before:bg-gradient-to-b before:to-transparent cursor-pointer transition-transform active:scale-[0.96] subpixel-antialiased gap-2 h-10 px-4 py-2 before:rounded-xl hover:bg-[color:var(--hover-bg)] before:border-[color:var(--border)] before:from-[color:var(--gradient)] hover:opacity-80 rounded-xl duration-400 ease-out group shadow-black hover:scale-110";
const CTA_STYLE = {
  backgroundColor: "#00bbff",
  color: "#000000",
  borderColor: "rgba(0, 187, 255, 0.5)",
  "--hover-bg": "rgba(0, 187, 255, 0.9)",
  "--border": "rgba(255, 255, 255, 0.6)",
  "--gradient": "rgba(255, 255, 255, 0.3)",
  "--shadow-color": "rgba(0, 187, 255, 0.2)",
  boxShadow: "0 4px 5px 0px var(--shadow-color)",
  transition: "all 0.2s ease-in-out",
} as const;

// The Spinner HeroUI paints inside a loading button of size md: size sm,
// `color="current"`.
const SPINNER_BASE = "relative inline-flex flex-col gap-2 items-center justify-center";
const SPINNER_WRAPPER = "relative flex w-5 h-5";
const SPINNER_CIRCLE_1 =
  "absolute w-full h-full rounded-full border-2 border-b-current animate-spinner-ease-spin border-solid border-t-transparent border-l-transparent border-r-transparent";
const SPINNER_CIRCLE_2 =
  "absolute w-full h-full rounded-full border-2 border-b-current opacity-75 animate-spinner-linear-spin border-dotted border-t-transparent border-l-transparent border-r-transparent";

const PAGE = "relative flex min-h-screen w-full flex-col items-center";
const HERO =
  "relative z-10 flex w-full max-w-5xl flex-col items-center gap-4 px-6 pb-8 pt-24 sm:pt-32";
const HERO_TITLE =
  "text-4xl font-medium text-white sm:text-7xl font-serif mt-8";
const HERO_COPY = "max-w-xl text-center text-lg text-zinc-400";
const SECTION = "relative z-10 w-full max-w-5xl px-4 sm:px-6 py-16";
const SECTION_GRID = "grid grid-cols-1 items-center gap-8 md:grid-cols-2";
const IMAGE_BOX =
  "relative aspect-video w-full overflow-hidden rounded-4xl bg-zinc-900";
const SECTION_CONTENT =
  "flex flex-col items-center gap-6 text-center";
const SECTION_TITLE = "text-5xl font-medium text-white font-serif";
const SECTION_COPY = "text-sm text-zinc-400";
const SECTION_LINKS = "flex items-center gap-4 text-sm text-zinc-500";
const SECTION_LINK =
  "flex items-center gap-1 transition hover:text-zinc-300";

const CONTENT_ALIGNMENT = {
  left: "md:items-start md:text-left",
  right: "md:items-end md:text-right",
  center: "md:items-center md:text-center",
} as const;

// ---------------------------------------------------------------------------
// Pieces
// ---------------------------------------------------------------------------

const Spinner = (h: DownloadH): DownloadContent =>
  h.div
    .class(SPINNER_BASE)
    .attr("data-slot", "base")
    .children(
      h.div
        .class(SPINNER_WRAPPER)
        .children(
          h.i.class(SPINNER_CIRCLE_1),
          h.i.class(SPINNER_CIRCLE_2),
        ),
    );

/** `ProgressiveImage`'s settled frame: the webp layer, then the png layer. */
const SectionImage = (
  h: DownloadH,
  webpSrc: string,
  pngSrc: string,
  alt: string,
  imageClassName: string,
): DownloadContent =>
  h.div
    .class("relative h-full w-full")
    .children(
      h.img
        .attr("src", webpSrc)
        .attr("alt", `${alt} webp`)
        .attr("width", "1920")
        .attr("height", "1080")
        .attr("sizes", "100vw")
        .attr("loading", "lazy")
        .style({ width: "100%", height: "100%", objectFit: "cover" })
        .class(`${imageClassName} transition duration-200 opacity-100`),
      h.img
        .attr("src", pngSrc)
        .attr("alt", `${alt} png`)
        .attr("width", "1920")
        .attr("height", "1080")
        .attr("sizes", "100vw")
        .attr("loading", "lazy")
        .attr("fetchpriority", "low")
        .style({
          width: "100%",
          height: "100%",
          objectFit: "cover",
          position: "absolute",
          top: "0",
          left: "0",
        })
        .class(`${imageClassName} transition-opacity opacity-100`),
    );

/** HeroUI's `Chip`: a `div` box with the label in its content span. */
const Chip = (
  h: DownloadH,
  className: string,
  label: string,
): DownloadContent =>
  h.div
    .class(className)
    .children(h.span.class(CHIP_CONTENT).children(label));

const ChevronDown = (h: DownloadH): DownloadContent =>
  h.svg
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("width", "17")
    .attr("height", "17")
    .attr("viewBox", "0 0 24 24")
    .attr("fill", "none")
    .attr("stroke", "currentColor")
    .attr("stroke-width", "2")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round")
    .children(h.path.attr("d", "m6 9 6 6 6-6"));

const ChevronRight = (h: DownloadH): DownloadContent =>
  h.svg
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("width", "17")
    .attr("height", "17")
    .attr("viewBox", "0 0 24 24")
    .attr("fill", "none")
    .attr("stroke", "currentColor")
    .attr("stroke-width", "2")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round")
    .children(h.path.attr("d", "m9 18 6-6-6-6"));

/** The OS glyph inside a button's startContent, in its 16px box. */
const OsIcon = (
  h: DownloadH,
  os: DesktopOS,
  invert: boolean,
): DownloadContent =>
  h.div
    .class("relative h-4 w-4")
    .children(
      h.img
        .attr("src", OS_META[os].icon)
        .attr("alt", "")
        .attr("width", String(OS_ICON_SIZE[os].width))
        .attr("height", String(OS_ICON_SIZE[os].height))
        .attr("sizes", "16px")
        .class(
          invert
            ? "absolute inset-0 h-full w-full object-contain filter invert"
            : "absolute inset-0 h-full w-full object-contain",
        ),
    );


/**
 * One desktop control: loading while the release query settles, a releases
 * link when the release publishes no binary for this OS, an arch-labelled
 * download when it does, and the arch dropdown beside it when more than one
 * binary exists.
 */
const DesktopDownloadButton = (
  h: DownloadH,
  downloads: Record<DesktopOS, DesktopVariant[]> | null,
  detected: { os: DesktopOS; arch: DesktopArch } | null,
  archOverride: DesktopArch | null,
  os: DesktopOS,
  isPrimary: boolean,
  key: string,
): DownloadContent => {
  const meta = OS_META[os];
  const buttonClass = isPrimary ? BUTTON_SOLID : BUTTON_FLAT;
  const invertIcon = os === "mac" && !isPrimary;
  const icon = OsIcon(h, os, invertIcon);
  const baseLabel = isPrimary ? `Download for ${meta.name}` : meta.name;

  if (downloads === null) {
    return h.button
      .key(key)
      .class(`${buttonClass} opacity-disabled pointer-events-none`)
      .attr("type", "button")
      .attr("disabled", "true")
      .attr("aria-disabled", "true")
      .attr("data-loading", "true")
      .attr("data-disabled", "true")
      .children(icon, Spinner(h), baseLabel);
  }

  const available = downloads[os].filter(
    (variant) => variant.downloadUrl !== null,
  );

  if (available.length === 0) {
    return h.a
      .key(key)
      .attr("href", GITHUB_RELEASES_BASE)
      .attr("target", "_blank")
      .attr("rel", "noopener noreferrer")
      .class(buttonClass)
      .children(icon, baseLabel);
  }

  const defaultArch =
    detected !== null &&
    detected.os === os &&
    available.some((variant) => variant.arch === detected.arch)
      ? detected.arch
      : available[0].arch;
  const effectiveArch =
    archOverride !== null &&
    available.some((variant) => variant.arch === archOverride)
      ? archOverride
      : defaultArch;
  const selected =
    available.find((variant) => variant.arch === effectiveArch) ?? available[0];
  const label =
    available.length > 1 ? `${baseLabel} (${selected.label})` : baseLabel;

  const mainButton = h.a
    .key(`${key}-download`)
    .attr("href", selected.downloadUrl ?? "#")
    .attr("target", "_blank")
    .attr("rel", "noopener noreferrer")
    .class(`${buttonClass} ${BUTTON_IN_GROUP}`)
    .children(icon, label);

  if (available.length === 1) return mainButton;

  return h.div
    .key(key)
    .class("inline-flex items-center justify-center h-auto")
    .attr("role", "group")
    .children(
      mainButton,
      h.button
        .key(`${key}-arch`)
        .class(
          `${isPrimary ? BUTTON_SOLID_ICON : BUTTON_FLAT_ICON} ${BUTTON_IN_GROUP}`,
        )
        .attr("type", "button")
        .attr("tabindex", "0")
        .attr("data-hover", "false")
        .attr("data-focus", "false")
        .attr("data-focus-visible", "false")
        .attr("data-disabled", "false")
        .attr("data-pressed", "false")
        .attr("aria-label", `${meta.name} architecture options`)
        .attr("aria-haspopup", "menu")
        .children(ChevronDown(h)),
    );
};

interface SectionProps {
  readonly webpSrc: string;
  readonly pngSrc: string;
  readonly imageAlt: string;
  readonly imagePosition: "left" | "right";
  readonly imageClassName: string;
  readonly contentAlignment: "left" | "right" | "center";
  readonly chip?: { readonly className: string; readonly label: string };
  readonly title: string;
  readonly description: string;
  readonly actions: View.Content<typeof DownloadMessage.Type, never>;
  readonly extra: View.Content<typeof DownloadMessage.Type, never>;
}

const Section = (h: DownloadH, props: SectionProps): DownloadContent =>
  h.section
    .class(SECTION)
    .children(
      h.div
        .class(SECTION_GRID)
        .children(
          h.div
            .class(
              `${IMAGE_BOX} ${props.imagePosition === "right" ? "md:order-2" : ""}`,
            )
            .children(
              SectionImage(
                h,
                props.webpSrc,
                props.pngSrc,
                props.imageAlt,
                props.imageClassName,
              ),
            ),
          h.div
            .class(
              `${SECTION_CONTENT} ${CONTENT_ALIGNMENT[props.contentAlignment]}`,
            )
            .children(
              props.chip === undefined
                ? null
                : Chip(h, props.chip.className, props.chip.label),
              h.div
                .class("flex flex-col gap-2")
                .children(
                  h.h2.class(SECTION_TITLE).children(props.title),
                  h.p.class(SECTION_COPY).children(props.description),
                ),
              props.actions,
              props.extra,
            ),
        ),
    );

const ReleaseLink = (h: DownloadH, href: string, label: string): DownloadContent =>
  h.a
    .attr("href", href)
    .attr("target", "_blank")
    .attr("rel", "noopener noreferrer")
    .class(SECTION_LINK)
    .children(label, UtilityIcon(h, "ArrowRight02Icon", 24, "h-4 w-4"));

const GetStartedButton = (h: DownloadH): DownloadContent =>
  h.div
    .class("relative z-2 flex flex-col items-center gap-4 group")
    .children(
      h.a
        .attr("href", "/signup")
        .children(
          h.button
            .style(CTA_STYLE)
            .class(CTA_BUTTON)
            .children(h.span.class("px-3").children("Get Started")),
        ),
    );

const releaseOf = (
  result: AsyncResult.AsyncResult<DesktopRelease, ApiError>,
): { release: DesktopRelease | null; pending: boolean } =>
  AsyncResult.match(result, {
    onInitial: () => ({ release: null, pending: true }),
    // A failed lookup degrades to the releases page, as React's catch does.
    onFailure: () => ({ release: null, pending: false }),
    onSuccess: ({ value }) => ({ release: value, pending: false }),
  });

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const DownloadPageDef = Html.component({
  name: "MarketingDownloadPage",
  model: DownloadModel,
  message: DownloadMessage,
  queries: {
    release: { query: GetLatestDesktopRelease, args: () => ({}) },
  },
});

export const DownloadPageNoDeps = DownloadPageDef.make({
  init: () => ({
    platform: detectPlatform(),
    archOverride: null,
  }),

  update: {
    NothingChanged: ($) => $.model,
  },

  view: (h, model) => {
    const snapshot = releaseOf(h.queries.release);
    const downloads = snapshot.pending
      ? null
      : buildDesktopDownloads(snapshot.release);
    const detected = detectedDesktopOf(model.platform);
    const primaryOs: DesktopOS = detected?.os ?? "mac";
    const secondaryOses = DESKTOP_OSES.filter((os) => os !== primaryOs);

    return h.div
      .class(PAGE)
      .children(
        h.section
          .class(HERO)
          .children(
            h.h1.class(HERO_TITLE).children("Download GAIA"),
            h.p
              .class(HERO_COPY)
              .children(
                "GAIA is available as a native desktop app in beta for macOS, Windows, and Linux, with mobile apps for iOS and Android in development. Choose the installer for your platform below: macOS has separate Apple Silicon and Intel builds, while Windows and Linux each use a single download. The page detects your platform and puts the matching download first, so you can start there if you are unsure which build to pick. The desktop app is the native option; the web app runs in your browser without an install. Use All releases for previous versions, and the release notes to see what changed in each update. The beta ships frequently, so check those notes after an update.",
              ),
          ),
        Section(h, {
          webpSrc: "/images/screenshots/desktop_dock.webp",
          pngSrc: "/images/screenshots/desktop_dock.png",
          imageAlt: "GAIA Desktop App",
          imagePosition: "left",
          imageClassName: "object-cover object-bottom",
          contentAlignment: "right",
          chip: { className: CHIP_SUCCESS, label: "Beta" },
          title: "Download for Desktop",
          description:
            "Get the native desktop experience with enhanced performance.",
          actions: h.div
            .class("flex flex-col gap-3 justify-center items-center")
            .children(
              DesktopDownloadButton(
                h,
                downloads,
                detected,
                model.archOverride,
                primaryOs,
                true,
                primaryOs,
              ),
              h.div
                .class("flex flex-wrap justify-center gap-2 md:justify-end")
                .children(
                  secondaryOses.map((os) =>
                    DesktopDownloadButton(
                      h,
                      downloads,
                      detected,
                      model.archOverride,
                      os,
                      false,
                      os,
                    ),
                  ),
                ),
            ),
          extra: h.div
            .class(SECTION_LINKS)
            .children(
              ReleaseLink(h, GITHUB_RELEASES_BASE, "All releases"),
              ReleaseLink(
                h,
                "https://docs.heygaia.io/release-notes",
                "Release Notes",
              ),
            ),
        }),
        Section(h, {
          webpSrc: "/images/screenshots/phone_dock.webp",
          pngSrc: "/images/screenshots/phone_dock.webp",
          imageAlt: "GAIA Mobile App",
          imagePosition: "right",
          imageClassName: "object-cover object-center",
          contentAlignment: "left",
          chip: { className: CHIP_WARNING, label: "Waitlist" },
          title: "Mobile Apps",
          description:
            "GAIA for iOS and Android is currently in development.",
          actions: h.div
            .class("flex flex-col gap-3")
            .children(
              h.a
                .attr("href", "https://heygaia.io/mobile-waitlist")
                .attr("target", "_blank")
                .attr("rel", "noopener noreferrer")
                .class(BUTTON_SOLID)
                .children("Sign up for waitlist", ChevronRight(h)),
              h.div
                .class("flex flex-wrap gap-2")
                .children(
                  h.button
                    .class(BUTTON_FLAT_DISABLED)
                    .attr("type", "button")
                    .attr("disabled", "true")
                    .attr("data-disabled", "true")
                    .attr("tabindex", "-1")
                    .attr("aria-disabled", "true")
                    .children(
                      h.div
                        .class("relative h-4 w-4")
                        .children(
                          h.img
                            .attr("src", "/images/icons/apple.svg")
                            .attr("alt", "")
                            .attr("width", String(APPLE_ICON.width))
                            .attr("height", String(APPLE_ICON.height))
                            .attr("sizes", "16px")
                            .class(
                              "absolute inset-0 h-full w-full object-contain",
                            ),
                        ),
                      "App Store",
                    ),
                  h.button
                    .class(BUTTON_FLAT_DISABLED)
                    .attr("type", "button")
                    .attr("disabled", "true")
                    .attr("data-disabled", "true")
                    .attr("tabindex", "-1")
                    .attr("aria-disabled", "true")
                    .children(
                      h.div
                        .class("relative h-4 w-4")
                        .children(
                          h.img
                            .attr("src", "/images/icons/google_play.svg")
                            .attr("alt", "")
                            .attr("width", String(GOOGLE_PLAY_ICON.width))
                            .attr("height", String(GOOGLE_PLAY_ICON.height))
                            .attr("sizes", "16px")
                            .class(
                              "absolute inset-0 h-full w-full object-contain",
                            ),
                        ),
                      "Google Play",
                    ),
                ),
            ),
          extra: h.div
            .class(SECTION_LINKS)
            .children(
              ReleaseLink(
                h,
                "https://docs.heygaia.io/release-notes",
                "Release Notes",
              ),
            ),
        }),
        Section(h, {
          webpSrc: "/images/screenshots/website_tab.webp",
          pngSrc: "/images/screenshots/website_tab.png",
          imageAlt: "GAIA Web App",
          imagePosition: "left",
          imageClassName: "object-cover object-top",
          contentAlignment: "right",
          title: "Get Started on the Web",
          description:
            "No download required. Access GAIA directly from your browser.",
          actions: GetStartedButton(h),
          extra: h.div
            .class(SECTION_LINKS)
            .children(
              ReleaseLink(
                h,
                "https://docs.heygaia.io/release-notes",
                "Release Notes",
              ),
            ),
        }),
      );
  },
});

export const DownloadPage = DownloadPageNoDeps.pipe(
  Component.provide([GetLatestDesktopRelease.layer]),
);
