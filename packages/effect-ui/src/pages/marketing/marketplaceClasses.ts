export const HEADER = "mb-12";
export const HEADER_TITLE =
  "mb-4 font-serif text-5xl font-normal text-foreground md:text-7xl";
export const HEADER_COPY = "max-w-2xl text-lg font-light text-foreground-500";

export const FILTERS = "mb-8 space-y-4";
export const FILTERS_ROW =
  "flex flex-col gap-3 sm:flex-row sm:items-start sm:gap-5";
export const CHIPS = "flex flex-1 min-w-0 flex-wrap items-center gap-2";
export const CONTROLS = "flex shrink-0 items-center gap-3";

// `chip({ variant: "solid", color: "primary", size: "lg" })` plus the call
// site's "cursor-pointer font-light! backdrop-blur-2xl!".
export const CHIP_SOLID =
  "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-2 h-8 text-medium rounded-full bg-primary text-primary-foreground cursor-pointer font-light! backdrop-blur-2xl!";
// `chip({ variant: "flat", color: "default", size: "lg" })` plus the call
// site's classes; the merge keeps both the theme's bg-default/40 and the
// call site's bg-white/5!.
export const CHIP_FLAT =
  "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-2 h-8 text-medium rounded-full bg-default/40 cursor-pointer font-light! backdrop-blur-2xl! bg-white/5! text-foreground-500";
export const CHIP_CONTENT = "flex-1 text-inherit font-normal px-2";

// `select({ variant: "flat", color: "default", size: "md" })` with `w-40`.
export const SELECT_BASE =
  "group inline-flex flex-col relative w-40 transition-background motion-reduce:transition-none !duration-150";
export const SELECT_MAIN_WRAPPER = "w-full flex flex-col";
export const SELECT_TRIGGER =
  "relative px-3 gap-3 w-full inline-flex flex-row items-center shadow-xs tap-highlight-transparent group-data-[focus=true]:bg-default-200 h-10 min-h-10 rounded-medium bg-default-100 data-[hover=true]:bg-default-200 outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2";
export const SELECT_INNER_WRAPPER =
  "inline-flex h-fit w-[calc(100%_-theme(spacing.6))] min-h-4 items-center gap-1.5 box-border";
export const SELECT_VALUE =
  "text-foreground-500 font-normal w-full text-start text-small truncate group-data-[has-value=true]:text-default-foreground";
export const SELECT_ICON =
  "absolute end-3 w-4 h-4 transition-transform duration-150 ease motion-reduce:transition-none data-[open=true]:rotate-180";
export const NATIVE_SELECT =
  "absolute inset-0 z-10 h-full w-full cursor-pointer appearance-none border-0 bg-transparent p-0 opacity-0 outline-none";

// `input({ variant: "flat", color: "default", size: "md" })` merged with the
// call site's "flex-1 sm:w-72 sm:flex-none min-w-0".
export const INPUT_BASE =
  "group flex flex-col data-[hidden=true]:hidden w-full relative justify-end data-[has-label=true]:mt-[calc(var(--heroui-font-size-small)_+_10px)] flex-1 sm:w-72 sm:flex-none min-w-0";
export const INPUT_MAIN_WRAPPER = "h-full flex flex-col";
export const INPUT_WRAPPER =
  "relative w-full inline-flex tap-highlight-transparent flex-row items-center shadow-xs px-3 gap-3 bg-default-100 data-[hover=true]:bg-default-200 group-data-[focus=true]:bg-default-100 h-10 min-h-10 rounded-medium transition-background motion-reduce:transition-none !duration-150 outline-solid outline-transparent group-data-[focus-visible=true]:z-10 group-data-[focus-visible=true]:ring-2 group-data-[focus-visible=true]:ring-focus group-data-[focus-visible=true]:ring-offset-2 group-data-[focus-visible=true]:ring-offset-background";
export const INPUT_INNER_WRAPPER =
  "inline-flex w-full items-center h-full box-border";
export const INPUT_FIELD =
  "w-full font-normal bg-transparent !outline-solid placeholder:text-foreground-500 focus-visible:outline-solid outline-transparent data-[has-start-content=true]:ps-1.5 data-[has-end-content=true]:pe-1.5 data-[type=color]:rounded-none file:cursor-pointer file:bg-transparent file:border-0 autofill:bg-transparent bg-clip-text dark:autofill:[-webkit-text-fill-color:hsl(var(--heroui-foreground))] [&::-ms-reveal]:hidden text-small group-data-[has-value=true]:text-default-foreground";

export const COUNT = "mb-6 text-sm text-zinc-500";
export const GRID = "grid grid-cols-1 gap-6 md:grid-cols-2 lg:grid-cols-3";
export const EMPTY = "py-20 text-center";
export const EMPTY_TITLE = "text-zinc-400";
export const EMPTY_HINT = "mt-2 text-sm text-zinc-500";
export const PAGINATION_CONTAINER = "mt-12 flex justify-center";

export const PAGINATION_BASE =
  "p-2.5 -m-2.5 overflow-x-scroll scrollbar-hide cursor-pointer!";
export const PAGINATION_WRAPPER =
  "flex flex-nowrap h-fit max-w-fit relative gap-1 items-center overflow-visible rounded-medium";
export const PAGINATION_ITEM =
  "tap-highlight-transparent select-none touch-none border-medium border-default data-[pressed=true]:scale-[0.97] transition-transform-background flex flex-wrap truncate box-border items-center justify-center text-default-foreground outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 data-[disabled=true]:text-default-300 data-[disabled=true]:pointer-events-none shadow-xs bg-default-50 [&[data-hover=true]:not([data-active=true])]:bg-default-100 active:bg-default-200 min-w-9 w-auto h-9 text-small px-2 rounded-medium";
export const PAGINATION_ARROW =
  "flex flex-wrap truncate box-border items-center justify-center text-default-foreground outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 data-[disabled=true]:text-default-300 data-[disabled=true]:pointer-events-none shadow-xs bg-default-50 [&[data-hover=true]:not([data-active=true])]:bg-default-100 active:bg-default-200 min-w-9 w-auto h-9 text-small px-2 rounded-medium";
export const PAGINATION_ELLIPSIS =
  "group-hover:hidden group-data-[focus-visible=true]:hidden";
export const PAGINATION_FORWARD =
  "hidden group-hover:block group-data-[focus-visible=true]:block data-[before=true]:rotate-180";

// `skeleton({})` base and content, as in the integrations port.
export const SKELETON_BASE =
  "group relative overflow-hidden bg-content3 dark:bg-content2 pointer-events-none before:opacity-100 before:absolute before:inset-0 before:-translate-x-full before:border-t before:border-content4/30 before:bg-gradient-to-r before:from-transparent before:via-content4 dark:before:via-default-700/10 before:to-transparent after:opacity-100 after:absolute after:inset-0 after:-z-10 after:bg-content3 dark:after:bg-content2 data-[loaded=true]:pointer-events-auto data-[loaded=true]:overflow-visible data-[loaded=true]:!bg-transparent data-[loaded=true]:before:opacity-0 data-[loaded=true]:before:-z-10 data-[loaded=true]:before:animate-none data-[loaded=true]:after:opacity-0 before:animate-shimmer transition-background !duration-300";
export const SKELETON_CONTENT =
  "opacity-0 group-data-[loaded=true]:opacity-100 transition-opacity motion-reduce:transition-none !duration-300";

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

// `MarketplaceDirectory` and `HubPagination`.
export const DIRECTORY = "mt-24";
export const DIRECTORY_TITLE = "mb-8 text-2xl font-medium text-white";
export const DIRECTORY_GRID = "mb-12 grid gap-12 md:grid-cols-2";
export const DIRECTORY_LABEL = "mb-4 text-sm font-medium text-zinc-300";
export const DIRECTORY_LIST = "columns-2 gap-x-6 text-sm sm:columns-3";
export const DIRECTORY_ITEM = "mb-2 break-inside-avoid";
export const DIRECTORY_LINK = "text-zinc-400 hover:text-white";
export const HUB_NAV = "mt-4 mb-12 flex flex-wrap gap-2";
export const HUB_ITEM =
  "flex h-8 min-w-8 items-center justify-center gap-1.5 rounded-lg px-3 text-sm font-medium transition";
export const HUB_CURRENT = `${HUB_ITEM} bg-primary/10 text-primary`;
export const HUB_LINK = `${HUB_ITEM} bg-zinc-800 text-zinc-400 hover:bg-zinc-700 hover:text-white`;
