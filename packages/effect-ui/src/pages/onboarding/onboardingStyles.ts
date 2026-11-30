import type { OnboardingH } from "./onboardingModel";

export const TINTS = {
  rose: {
    idle: "bg-rose-400/15 text-rose-200",
    active: "bg-rose-300 text-rose-950",
  },
  amber: {
    idle: "bg-amber-400/15 text-amber-200",
    active: "bg-amber-300 text-amber-950",
  },
  emerald: {
    idle: "bg-emerald-400/15 text-emerald-200",
    active: "bg-emerald-300 text-emerald-950",
  },
  violet: {
    idle: "bg-violet-400/15 text-violet-200",
    active: "bg-violet-300 text-violet-950",
  },
  pink: {
    idle: "bg-pink-400/15 text-pink-200",
    active: "bg-pink-300 text-pink-950",
  },
  sky: {
    idle: "bg-sky-400/15 text-sky-200",
    active: "bg-sky-300 text-sky-950",
  },
  orange: {
    idle: "bg-orange-400/15 text-orange-200",
    active: "bg-orange-300 text-orange-950",
  },
  teal: {
    idle: "bg-teal-400/15 text-teal-200",
    active: "bg-teal-300 text-teal-950",
  },
  indigo: {
    idle: "bg-indigo-400/15 text-indigo-200",
    active: "bg-indigo-300 text-indigo-950",
  },
  fuchsia: {
    idle: "bg-fuchsia-400/15 text-fuchsia-200",
    active: "bg-fuchsia-300 text-fuchsia-950",
  },
} as const;

export const OPTION_STYLE: Readonly<
  Record<string, { readonly glyph: string; readonly tint: keyof typeof TINTS }>
> = {
  founder: { glyph: "Rocket01", tint: "rose" },
  executive: { glyph: "Briefcase01", tint: "amber" },
  sales: { glyph: "UserMultiple", tint: "emerald" },
  product: { glyph: "Puzzle", tint: "violet" },
  creative: { glyph: "PaintBoard", tint: "pink" },
  engineering: { glyph: "Code", tint: "sky" },
  marketing: { glyph: "Megaphone01", tint: "orange" },
  finance: { glyph: "ChartIncrease", tint: "teal" },
  student: { glyph: "Mortarboard01", tint: "indigo" },
  other: { glyph: "Sparkles", tint: "fuchsia" },

  inbox: { glyph: "Inbox", tint: "sky" },
  calendar: { glyph: "Calendar01", tint: "violet" },
  mornings: { glyph: "Sunrise", tint: "amber" },
  reminders: { glyph: "AlarmClock", tint: "emerald" },
  grunt_work: { glyph: "WorkflowSquare01", tint: "orange" },
  tools: { glyph: "Layers01", tint: "teal" },
  something_else: { glyph: "PencilEdit01", tint: "indigo" },

  founder_team_updates: { glyph: "UserGroup", tint: "rose" },
  founder_competitors: { glyph: "Telescope", tint: "fuchsia" },
  executive_reports: { glyph: "File01", tint: "amber" },
  executive_decisions: { glyph: "Flag01", tint: "rose" },
  sales_leads: { glyph: "Target01", tint: "emerald" },
  sales_call_research: { glyph: "Search01", tint: "teal" },
  product_feedback: { glyph: "Comment01", tint: "violet" },
  product_specs: { glyph: "TaskEdit01", tint: "pink" },
  marketing_content: { glyph: "PencilEdit02", tint: "orange" },
  marketing_reports: { glyph: "ChartBarLine", tint: "amber" },
  engineering_prs: { glyph: "GitPullRequest", tint: "sky" },
  engineering_notifications: { glyph: "Notification01", tint: "rose" },
  finance_numbers: { glyph: "UserCheck01", tint: "teal" },
  finance_reports: { glyph: "Analytics01", tint: "emerald" },
  creative_revisions: { glyph: "Message01", tint: "pink" },
  creative_deadlines: { glyph: "Hourglass", tint: "orange" },
  student_assignments: { glyph: "CheckList", tint: "indigo" },
  student_exams: { glyph: "BookOpen01", tint: "violet" },
};

// HeroUI `Chip` size="lg" radius="full" variant="flat" color="default"; each
// caller's `classNames.base` replaces the tint through tailwind-merge.
export const CHIP_BASE =
  "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-2 h-8 rounded-full";
/** HeroUI pads the label 4px further left when a start icon sits in the chip. */
export const CHIP_CONTENT = "flex-1 text-inherit px-2 pl-1 font-medium";
export const CHIP_DISABLED = "opacity-disabled pointer-events-none";
export const CHIP_ICON = "max-h-[80%] size-4 shrink-0";
export const CHIP_END_ICON = "max-h-[80%] size-3.5 shrink-0";

// HeroUI `Button` size="md" radius="full" variant="flat" color="default".
export const BUTTON_FLAT_MD =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 px-4 min-w-20 h-10 text-small gap-2 rounded-full [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none bg-default/40 text-default-700 data-[hover=true]:opacity-hover";

// HeroUI `Button` size="sm" radius="full" variant="flat" color="warning".
export const BUTTON_FLAT_WARNING_SM =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 px-3 min-w-16 h-8 text-tiny gap-2 rounded-full [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none bg-warning/20 text-warning-700 dark:text-warning data-[hover=true]:opacity-hover";

/** `RaisedButton` with onboarding's `#00bbff`, merged as `cn` resolves it. */
export const CTA_CLASS =
  "inline-flex items-center justify-center overflow-hidden dark:bg-zinc-500 dark:text-white whitespace-nowrap text-sm font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50 relative bg-primary text-primary-foreground border border-primary/50 shadow-md before:absolute before:inset-0 before:border-t before:bg-gradient-to-b before:to-transparent cursor-pointer transition-transform duration-200 active:scale-[0.96] subpixel-antialiased gap-2 h-10 px-4 py-2 rounded-xl before:rounded-xl hover:bg-[color:var(--hover-bg)] before:border-[color:var(--border)] before:from-[color:var(--gradient)] hover:opacity-80";

/** `RaisedButton color="black" className="pr-3 pl-2"`, merged as `cn` resolves it. */
export const PLATFORM_BUTTON_CLASS =
  "before:hidden hover:scale-[0.98] inline-flex items-center justify-center overflow-hidden dark:bg-zinc-500 dark:text-white whitespace-nowrap text-sm font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50 relative bg-primary text-primary-foreground hover:bg-primary/90 border border-primary/50 shadow-md before:absolute before:inset-0 before:border-t before:border-white/40 before:bg-gradient-to-b before:from-white/20 before:to-transparent cursor-pointer transition-transform duration-200 active:scale-[0.96] subpixel-antialiased gap-2 h-10 px-4 py-2 rounded-xl before:rounded-xl pr-3 pl-2";

// HeroUI `Input` variant="flat" size="sm" radius="lg" without a label: the
// label placement resolves to `outside`, so the base keeps its outside slot.
export const INPUT_BASE =
  "group flex flex-col data-[hidden=true]:hidden w-full relative justify-end data-[has-label=true]:mt-[calc(var(--heroui-font-size-small)_+_8px)] max-w-56";
export const INPUT_MAIN_WRAPPER = "h-full flex flex-col";
export const INPUT_WRAPPER =
  "relative w-full inline-flex tap-highlight-transparent flex-row items-center shadow-xs gap-3 bg-default-100 data-[hover=true]:bg-default-200 group-data-[focus=true]:bg-default-100 h-8 min-h-8 px-2 rounded-large transition-background motion-reduce:transition-none !duration-150 outline-solid outline-transparent group-data-[focus-visible=true]:z-10 group-data-[focus-visible=true]:ring-2 group-data-[focus-visible=true]:ring-focus group-data-[focus-visible=true]:ring-offset-2 group-data-[focus-visible=true]:ring-offset-background";
export const INPUT_INNER_WRAPPER =
  "inline-flex w-full items-center h-full box-border";
export const INPUT_CLASS =
  "w-full font-normal bg-transparent !outline-solid placeholder:text-foreground-500 focus-visible:outline-solid outline-transparent data-[has-start-content=true]:ps-1.5 data-[has-end-content=true]:pe-1.5 data-[type=color]:rounded-none file:cursor-pointer file:bg-transparent file:border-0 autofill:bg-transparent bg-clip-text dark:autofill:[-webkit-text-fill-color:hsl(var(--heroui-foreground))] [&::-ms-reveal]:hidden text-small group-data-[has-value=true]:text-default-foreground";
export const INPUT_HELPER_WRAPPER =
  "hidden group-data-[has-helper=true]:flex p-1 relative flex-col gap-1.5";

// `MarkdownRenderer`'s two colour sets: chat bubbles invert on dark, the
// user bubble passes `lightBackground`.
export const PROSE_BOT_CLASS =
  "prose fadein-style max-w-none dark:prose-invert text-white";
export const PROSE_USER_CLASS =
  "prose fadein-style max-w-none text-black [--tw-prose-body:#000] [--tw-prose-headings:#000] [--tw-prose-bold:#000] [--tw-prose-links:#000] [--tw-prose-code:#000]";

// Streamdown's own block wrapper, inside the prose container it is given.
export const MARKDOWN_WRAPPER =
  "space-y-4 whitespace-normal [&>*:first-child]:mt-0 [&>*:last-child]:mb-0";

// `BlurStack` from `components/ui/blur-stack.tsx`, as raw CSS so the
// `-webkit-backdrop-filter` pair stays byte-exact. The shell passes the
// top config for the top edge and `BlurStack`'s default for the bottom.
interface BlurLayer {
  readonly blur: number;
  readonly maskStops: readonly [number, number, number, number];
}

export const TOP_BLUR_LAYERS: readonly BlurLayer[] = [
  { blur: 0.5, maskStops: [62.5, 75, 87.5, 100] },
  { blur: 1, maskStops: [50, 62.5, 75, 87.5] },
  { blur: 2, maskStops: [37.5, 50, 62.5, 75] },
  { blur: 4, maskStops: [25, 37.5, 50, 62.5] },
  { blur: 8, maskStops: [12.5, 25, 37.5, 50] },
  { blur: 16, maskStops: [0, 12.5, 25, 37.5] },
  { blur: 32, maskStops: [0, 0, 12.5, 25] },
  { blur: 64, maskStops: [0, 0, 0, 12.5] },
];

export const BOTTOM_BLUR_LAYERS: readonly BlurLayer[] = [
  { blur: 0.5, maskStops: [0, 12.5, 25, 37.5] },
  { blur: 1, maskStops: [12.5, 25, 37.5, 50] },
  { blur: 2, maskStops: [25, 37.5, 50, 62.5] },
  { blur: 4, maskStops: [37.5, 50, 62.5, 75] },
  { blur: 8, maskStops: [50, 62.5, 75, 87.5] },
  { blur: 16, maskStops: [62.5, 75, 87.5, 100] },
  { blur: 32, maskStops: [75, 87.5, 100, 100] },
  { blur: 64, maskStops: [87.5, 100, 100, 100] },
];

export const BlurStack = (
  h: OnboardingH,
  className: string,
  layers: readonly BlurLayer[],
) =>
  h.div.class(className).children(
    h.div.attr("style", "position:absolute;inset:0;overflow:hidden").children(
      layers.map((layer, index) => {
        const [start, solidStart, solidEnd, end] = layer.maskStops;
        const mask = `linear-gradient(rgba(0,0,0,0) ${start}%, rgb(0,0,0) ${solidStart}%, rgb(0,0,0) ${solidEnd}%, rgba(0,0,0,0) ${end}%)`;
        return h.div
          .key(`blur-${index}`)
          .attr(
            "style",
            [
              "opacity:1",
              "position:absolute",
              "inset:0",
              `z-index:${index + 1}`,
              `mask-image:${mask}`,
              "border-radius:0",
              "pointer-events:none",
              `backdrop-filter:blur(${layer.blur}px)`,
              `-webkit-backdrop-filter:blur(${layer.blur}px)`,
            ].join(";"),
          );
      }),
    ),
  );
