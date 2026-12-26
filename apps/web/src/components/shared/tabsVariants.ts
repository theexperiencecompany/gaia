import { tv } from "tailwind-variants";

/**
 * v2's tabs on v3's Tabs parts, slot names as in HeroUI's own tabsVariants.
 * variant styles the list, indicator and panel (solid fills the list; light and
 * underlined do not); size styles each tab; shape pill rounds list, tabs and
 * indicator fully; color accent puts the selected tab on the accent (an
 * underlined one keeps its text and 2px rule in the accent); panel
 * flush drops the panel inset for content that lays itself out.
 */
export const tabsVariants = tv({
  slots: {
    base: "",
    // v2's tab list scrolled sideways once it outgrew its box instead of spilling past it
    tabList: "no-scrollbar overflow-x-auto",
    // v2 kept a tab label on one line; v3 wraps an icon + label tab inside a fit-width list
    tab: "whitespace-nowrap",
    tabIndicator: "",
    tabPanel: "",
  },
  variants: {
    variant: {
      solid: {
        base: "gap-0",
        tabList: "w-fit min-w-0 gap-2 rounded-xl bg-card p-1",
        tabIndicator: "rounded-lg bg-control",
        tabPanel: "mt-0 px-1 py-3",
      },
      light: {
        base: "gap-0",
        tabList: "w-fit min-w-0 gap-2 rounded-xl bg-transparent p-1",
        tabIndicator: "rounded-lg bg-control",
        tabPanel: "mt-0 px-1 py-3",
      },
      underlined: {
        base: "gap-0",
        tabList: "w-fit min-w-0 gap-2 rounded-xl bg-transparent p-1",
        tabIndicator:
          "start-[10%] top-auto bottom-0 h-0.5 w-[80%] rounded-none bg-foreground shadow-none",
        tabPanel: "mt-0 px-1 py-3",
      },
      // a full-width track set into a card
      sunken: {
        base: "w-full gap-0",
        tabList: "w-full min-w-0 gap-2 rounded-xl bg-inset p-1",
        tabIndicator: "rounded-lg bg-control",
        tabPanel: "mt-0 px-1 pt-3 pb-1",
      },
    },
    size: {
      sm: {
        tab: "h-7 w-full rounded-lg px-3 py-1 text-xs font-normal text-muted",
      },
      md: {
        tab: "h-8 w-full rounded-lg px-3 py-1 text-sm font-normal text-muted",
      },
      lg: {
        tabList: "rounded-2xl",
        tab: "h-9 w-full rounded-xl px-3 py-1 text-base font-normal text-muted",
        tabIndicator: "rounded-xl",
      },
    },
    color: {
      default: { tab: "data-[selected=true]:text-default-foreground" },
      accent: {
        base: "gaia-tabs-accent",
        tab: "data-[selected=true]:text-accent-foreground",
        tabIndicator: "rounded-lg bg-accent shadow-none",
      },
    },
    shape: {
      default: {},
      pill: {
        tabList: "rounded-full",
        tab: "rounded-full",
        tabIndicator: "rounded-full",
      },
    },
    /** snug narrows each tab, for many of them in a narrow column. */
    inset: {
      default: {},
      snug: { tab: "px-1.5" },
    },
    panel: {
      default: {},
      flush: { tabPanel: "p-0" },
    },
  },
  compoundVariants: [
    {
      variant: "underlined",
      color: "default",
      class: { tab: "data-[selected=true]:text-foreground" },
    },
    {
      variant: "underlined",
      color: "accent",
      class: {
        tab: "data-[selected=true]:text-accent",
        tabIndicator: "rounded-none",
      },
    },
  ],
  defaultVariants: {
    size: "md",
    shape: "default",
    color: "default",
    inset: "default",
    panel: "default",
  },
});
