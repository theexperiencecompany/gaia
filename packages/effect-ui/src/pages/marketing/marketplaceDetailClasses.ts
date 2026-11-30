// ---------------------------------------------------------------------------
// Classes
// ---------------------------------------------------------------------------

export const PAGE = "relative";
export const VIEWPORT =
  "flex min-h-screen w-screen justify-center overflow-y-auto pt-34 pb-20 relative z-1";
export const CONTAINER =
  "container mx-auto w-full max-w-5xl space-y-5 px-4 sm:px-6";

// IntegrationHeader
export const HEADER =
  "flex w-full flex-col items-start justify-between gap-4 sm:flex-row sm:gap-2";
export const HEADER_TEXT = "flex-1 space-y-2";
export const HEADER_TITLE_ROW = "flex items-center gap-4";
export const HEADER_ICON_BOX =
  "flex max-w-12 min-w-12 min-h-12 max-h-12 items-center justify-center rounded-lg overflow-hidden";
export const HEADER_FALLBACK_ICON =
  "flex h-16 w-16 aspect-square items-center justify-center rounded-xl bg-zinc-700 font-medium text-zinc-300";
export const HEADER_TITLE = "text-5xl font-medium text-foreground";
export const HEADER_DESCRIPTION =
  "text-lg leading-relaxed text-zinc-500 max-w-5xl mt-6";
export const HEADER_ACTIONS = "flex items-center gap-3";

// `button({ variant: "flat" })` with the call site's "font-light text-zinc-400".
export const SHARE_BUTTON =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 px-4 min-w-20 h-10 text-small gap-2 rounded-medium [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none bg-default/40 data-[hover=true]:opacity-hover font-light text-zinc-400";

/**
 * `RaisedButton`'s cva base at its default size, then `cn()` with the custom
 * colour's hover overrides and the call site's "shrink-0".
 */
export const RAISED_BUTTON =
  "inline-flex items-center justify-center overflow-hidden dark:bg-zinc-500 dark:text-white whitespace-nowrap text-sm font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50 relative bg-primary text-primary-foreground border border-primary/50 shadow-md before:absolute before:inset-0 before:border-t before:bg-gradient-to-b before:to-transparent cursor-pointer transition-transform duration-200 active:scale-[0.96] subpixel-antialiased gap-2 h-10 px-4 py-2 rounded-xl before:rounded-xl hover:bg-[color:var(--hover-bg)] before:border-[color:var(--border)] before:from-[color:var(--gradient)] hover:opacity-80 shrink-0";

/** `RaisedButton`'s inline styles for `color="#00bbff"`. */
export const RAISED_STYLE = {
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

// IntegrationMetaBar
export const META_BAR = "flex flex-wrap items-start gap-4";
export const META_CARD =
  "flex items-center gap-2 rounded-xl bg-zinc-900/50 backdrop-blur-md px-4 py-3";
export const META_LABEL = "text-xs text-zinc-500";
export const META_VALUE = "text-sm text-zinc-300";
export const META_VALUE_ROW = "flex items-center gap-1 text-sm text-zinc-300";
export const META_GAIA_AVATAR =
  "flex h-8 w-8 items-center justify-center overflow-hidden";

// Section cards
export const SECTION =
  "rounded-3xl bg-zinc-900/50 backdrop-blur-md p-8 space-y-6";
export const SECTION_TITLE = "text-2xl font-medium text-foreground mb-2";
export const SECTION_COPY = "text-zinc-400 text-sm leading-relaxed";

// IntegrationToolsCard
export const TOOLS_CARD =
  "flex flex-col relative overflow-hidden h-auto text-foreground box-border outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 shadow-medium transition-transform-background motion-reduce:transition-none bg-zinc-900/50 backdrop-blur-md outline-0 border-none rounded-3xl";
export const TOOLS_HEADER =
  "flex p-3 z-10 w-full justify-start items-center shrink-0 overflow-inherit color-inherit subpixel-antialiased rounded-t-large";
export const TOOLS_BODY =
  "relative flex w-full p-3 flex-auto flex-col place-content-inherit align-items-inherit h-auto break-words text-left overflow-y-auto subpixel-antialiased";
export const TOOLS_SCROLL =
  "overflow-y-auto data-[top-scroll=true]:[mask-image:linear-gradient(0deg,#000_calc(100%_-_var(--scroll-shadow-size)),transparent)] data-[bottom-scroll=true]:[mask-image:linear-gradient(180deg,#000_calc(100%_-_var(--scroll-shadow-size)),transparent)] data-[top-bottom-scroll=true]:[mask-image:linear-gradient(#000,#000,transparent_0,#000_var(--scroll-shadow-size),#000_calc(100%_-_var(--scroll-shadow-size)),transparent)] max-h-100";
export const TOOLS_EMPTY =
  "flex flex-col items-center justify-center py-8 text-center";
export const TOOLS_EMPTY_ICON = "text-foreground-300 mb-4";
export const TOOLS_EMPTY_COPY = "text-foreground-400 max-w-md text-sm";
export const TOOLS_GRID = "grid grid-cols-2 gap-4";

export const TOOL_CARD = "rounded-xl bg-zinc-800/50 p-3";
export const TOOL_NAME = "font-medium text-zinc-200";
export const TOOL_DESCRIPTION_BASE = "text-sm text-zinc-400";
// `button({ variant: "light", size: "sm", radius: "full" })` with the call
// site's "mt-1 h-auto min-w-0 px-2 py-1 text-xs text-zinc-500 ...".
export const TOOL_TOGGLE =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 gap-2 rounded-full [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none bg-transparent mt-1 h-auto min-w-0 px-2 py-1 text-xs text-zinc-500 data-[hover=true]:bg-transparent data-[hover=true]:text-zinc-300";

/**
 * The character count above which a tool description's two-line clamp is
 * assumed to truncate; see the header's "not ported" note.
 */
export const TOOL_CLAMP_CHARS = 120;

// IntegrationRelatedWorkflows, section variant
export const WORKFLOW_SECTION =
  "rounded-3xl bg-zinc-900/50 backdrop-blur-md p-8 space-y-6";
export const WORKFLOW_GRID =
  "grid grid-cols-1 gap-6 sm:grid-cols-2 lg:grid-cols-3";
export const WORKFLOW_CARD =
  "group relative z-1 flex h-full min-h-fit w-full flex-col gap-2 rounded-3xl outline-1 bg-zinc-800 outline-zinc-800/70 p-4 transition-all select-none";
export const WORKFLOW_LINK = "absolute inset-0 z-[1] rounded-3xl";
export const WORKFLOW_TOP = "flex items-start justify-between";
export const WORKFLOW_ICONS_ROW = "flex items-center gap-2";
export const WORKFLOW_RIGHT = "flex items-center gap-2";
export const WORKFLOW_TITLE = "line-clamp-2 text-lg font-medium";
export const WORKFLOW_DESCRIPTION =
  "mt-1 line-clamp-2 min-h-8 flex-1 text-xs text-zinc-500";
export const WORKFLOW_FOOTER = "mt-auto";
export const WORKFLOW_FOOTER_ROW =
  "mt-1 flex items-center justify-between gap-2";
export const WORKFLOW_BYLINE = "min-w-0 space-y-1";
export const WORKFLOW_CREATOR = "flex items-center gap-1.5";
export const WORKFLOW_CREATOR_AVATAR =
  "flex h-6 w-6 items-center justify-center overflow-hidden rounded-full";
export const WORKFLOW_CREATOR_NAME = "truncate text-xs text-zinc-400";
export const WORKFLOW_EXECUTIONS =
  "flex items-center gap-1 text-xs text-zinc-500";
export const WORKFLOW_ACTIONS = "flex items-center gap-3";
// `button({ variant: "solid", size: "sm", color: "primary" })` with
// "font-medium rounded-xl".
export const WORKFLOW_BUTTON =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 px-3 min-w-16 h-8 text-tiny gap-2 [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none bg-primary text-primary-foreground data-[hover=true]:opacity-hover font-medium rounded-xl";

export const VIEW_MORE_CARD =
  "group flex min-h-[180px] w-full flex-col items-center justify-center gap-2 rounded-3xl border-3 border-dashed border-zinc-700/60 bg-transparent text-zinc-400 transition-colors hover:border-transparent hover:bg-zinc-800 hover:text-zinc-100";
export const VIEW_MORE_ICON =
  "transition-transform group-hover:-translate-y-0.5 group-hover:translate-x-0.5";
export const VIEW_MORE_LABEL = "text-sm font-medium";

// IntegrationRichContent
export const RICH = "space-y-12 mt-4";
export const STEPS = "space-y-4";
export const STEP = "flex gap-5";
export const STEP_NUMBER_WRAP = "flex-shrink-0 flex items-start pt-0.5";
export const STEP_NUMBER =
  "h-8 w-8 rounded-full bg-[#00bbff]/10 flex items-center justify-center text-[#00bbff] text-sm font-semibold";
export const STEP_TITLE = "text-zinc-200 font-medium text-sm mb-1";
export const STEP_BODY = "text-zinc-400 text-sm leading-relaxed";
export const FAQ_SECTION =
  "rounded-3xl bg-zinc-900/50 backdrop-blur-md p-8 space-y-4";
export const CTA_SECTION =
  "rounded-3xl bg-gradient-to-br from-zinc-900/70 to-zinc-900/40 backdrop-blur-md p-8 space-y-4";
export const CTA_TITLE = "text-2xl font-medium text-foreground";
export const CTA_COPY = "text-zinc-400 text-sm leading-relaxed max-w-2xl";
// `button({ variant: "flat", color: "primary" })`, default size/radius.
export const CTA_BUTTON =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 px-4 min-w-20 h-10 text-small gap-2 rounded-medium [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none bg-primary/20 text-primary-600 data-[hover=true]:opacity-hover";
export const CROSS_LINKS =
  "space-y-2 border-t border-zinc-800/50 pt-4 text-sm text-zinc-500";
export const CROSS_LINK =
  "text-zinc-400 underline underline-offset-2 hover:text-zinc-200";

// Accordion (FAQAccordion: variant "light", className "p-0!", first open).
export const ACCORDION = "px-2 w-full p-0!";
export const ACCORDION_TRIGGER =
  "flex py-4 w-full h-full gap-3 items-center tap-highlight-transparent outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 transition-opacity";
export const ACCORDION_INDICATOR =
  "text-default-400 transition-transform rotate-0 data-[open=true]:-rotate-90 rtl:-rotate-180 rtl:data-[open=true]:-rotate-90";
export const ACCORDION_TITLE = "text-foreground text-lg font-medium";
export const ACCORDION_CONTENT = "py-2 text-base text-zinc-400 font-light pb-4";
export const ACCORDION_DIVIDER =
  "shrink-0 bg-divider border-none w-full h-divider";

// Related integrations / automate combos
export const RELATED_GRID =
  "grid grid-cols-1 gap-6 sm:grid-cols-2 lg:grid-cols-3";
export const COMBO_CARD =
  "group rounded-3xl bg-zinc-800 p-4 transition-colors select-none hover:bg-zinc-700/50";
export const COMBO_TITLE =
  "mb-1 text-base font-medium text-zinc-100 group-hover:text-primary";
export const COMBO_COPY = "line-clamp-2 text-sm leading-relaxed text-zinc-400";

// DocsGuidesSection with headingClassName "mb-2 text-2xl font-medium text-foreground".
export const DOCS_SECTION = "mb-16";
export const DOCS_TITLE = "mb-2 text-2xl font-medium text-foreground";
export const DOCS_GRID = "grid gap-4 sm:grid-cols-2";
export const DOCS_CARD =
  "group rounded-2xl bg-zinc-800 p-5 transition-colors hover:bg-zinc-700/50";
export const DOCS_CARD_TITLE =
  "mb-2 text-lg font-medium text-white transition-colors group-hover:text-primary";
export const DOCS_CARD_COPY = "text-sm leading-relaxed text-zinc-400";

// Cards (PublicIntegrationCard), as `/marketplace`'s grid paints them.
export const CARD =
  "group relative flex h-full min-h-fit w-full flex-col gap-3 rounded-3xl bg-zinc-800 p-4 outline-1 outline-zinc-800/70 transition-colors select-none cursor-pointer hover:bg-zinc-700/50";
export const CARD_TOP = "flex items-start gap-3";
export const CARD_ICON_TILE =
  "flex h-10 w-10 aspect-square shrink-0 items-center justify-center rounded-xl p-0";
export const CARD_TEXT = "flex flex-1 flex-col min-w-0";
export const CARD_TITLE = "text-base font-medium text-zinc-100 truncate";
export const CARD_CATEGORY = "text-xs text-zinc-500";
export const CARD_DESCRIPTION =
  "line-clamp-2 text-sm text-zinc-400 leading-relaxed";
export const CARD_FOOTER = "mt-auto flex items-center justify-between pt-1";
export const CARD_PLATFORM = "flex items-center gap-1.5";
export const CARD_GAIA_AVATAR =
  "flex h-7 w-7 items-center justify-center overflow-hidden rounded-full bg-zinc-800 p-0.5";
export const CARD_GAIA_NAME = "truncate text-xs text-zinc-400";
export const CARD_CREATOR = "flex items-center gap-2";
export const CARD_CREATOR_AVATAR =
  "flex h-6 w-6 items-center justify-center rounded-full overflow-hidden p-0";
export const CARD_CREATOR_NAME = "text-xs text-zinc-500 truncate max-w-40";
export const CARD_STATS = "flex items-center gap-4 text-xs text-zinc-500";
export const CARD_STAT = "flex items-center gap-1";
export const CARD_FALLBACK_ICON =
  "flex h-9 w-9 aspect-square items-center justify-center rounded-xl bg-zinc-700 text-sm font-medium text-zinc-300";
