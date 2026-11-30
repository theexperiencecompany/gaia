export const PRICING_SUBHEAD =
  "The cheapest hire you'll ever make, whether you're running a company or just trying to get through your week.";

// `grainTile` from apps/web/src/components/ui/GrainOverlay.tsx, inlined so the
// effect has no request or decode.
export const GRAIN_TILE =
  "url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='160' height='160' viewBox='0 0 160 160'%3E%3Cfilter id='n'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='0.9' numOctaves='1' stitchTiles='stitch'/%3E%3CfeColorMatrix type='saturate' values='0'/%3E%3C/filter%3E%3Crect width='160' height='160' filter='url(%23n)'/%3E%3C/svg%3E\")";

// HeroUI `tabs({ radius: "full", size: "lg" })`: base `p-1`, tabList, then each
// tab. The selected pill is drawn on the tab button; React's cursor span is
// measured by JavaScript and is invisible until it runs, so the same box paints
// here without measurement.
export const TAB_LIST =
  "relative flex p-1 h-fit gap-2 items-center flex-nowrap overflow-x-scroll scrollbar-hide bg-default-100 rounded-full";
export const TAB_BUTTON =
  "z-0 w-full px-3 py-1 flex group relative justify-center items-center cursor-pointer transition-opacity tap-highlight-transparent data-[disabled=true]:cursor-not-allowed data-[disabled=true]:opacity-30 data-[hover-unselected=true]:opacity-disabled outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 h-9 text-medium rounded-full";
export const TAB_SELECTED = "bg-background dark:bg-default shadow-small";
export const TAB_CONTENT =
  "relative z-10 whitespace-nowrap transition-colors text-default-500 group-data-[selected=true]:text-default-foreground";

// `chip({ color: "primary", size: "sm", variant: "solid" })`.
export const CHIP_PRIMARY =
  "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-1 h-6 text-tiny rounded-full bg-primary text-primary-foreground";
// `chip({ color: "success", size: "sm", variant: "flat" })`.
export const CHIP_SUCCESS =
  "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-1 h-6 text-tiny rounded-full bg-success/20 text-success-700 dark:text-success";
// `chip({ color: "success", variant: "flat", className: "text-xs" })`, the
// header's Current Plan badge: size md, then the caller's text-xs.
export const CHIP_CURRENT =
  "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-1 h-7 rounded-full bg-success/20 text-success-700 dark:text-success text-xs";
export const CHIP_CONTENT = "flex-1 text-inherit font-normal px-1";
export const CHIP_CURRENT_CONTENT = "flex-1 text-inherit font-normal px-2";

// RaisedButton's cva base + size="default" + `className="w-full"`, merged by
// `cn`, with the dynamic-color utilities appended for `color="#00bbff"`.
export const CTA_BUTTON =
  "inline-flex items-center justify-center overflow-hidden dark:bg-zinc-500 dark:text-white whitespace-nowrap text-sm font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50 relative bg-primary text-primary-foreground border border-primary/50 shadow-md before:absolute before:inset-0 before:border-t before:bg-gradient-to-b before:to-transparent cursor-pointer transition-transform duration-200 active:scale-[0.96] subpixel-antialiased gap-2 h-10 px-4 py-2 rounded-xl before:rounded-xl w-full hover:bg-[color:var(--hover-bg)] before:border-[color:var(--border)] before:from-[color:var(--gradient)] hover:opacity-80";

// getContrastColor's black text for #00bbff, with the translucent border and
// the custom properties RaisedButton's hover and ::before utilities read.
export const CTA_STYLE = {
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
