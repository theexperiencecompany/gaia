import type { View } from "@effect/ui";
import type { H } from "@effect/ui/html/Html";

// ---------------------------------------------------------------------------
// Buttons
// ---------------------------------------------------------------------------

export const BLUE_STYLE = {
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

const WHITE_STYLE = {
  background: "linear-gradient(rgb(255, 255, 255) 0%, rgb(235, 238, 240) 100%)",
  borderColor: "transparent",
  color: "#18181b",
  boxShadow:
    "rgba(0, 0, 0, 0.06) 0px 0px 0px 1px, rgba(0, 0, 0, 0.06) 0px 1px 2px -1px, rgba(0, 0, 0, 0.04) 0px 2px 4px 0px",
} as const;

/** `RaisedButton` with `color="#292929"` (Read Docs). */
export const DARK_STYLE = {
  backgroundColor: "#292929",
  color: "#ffffff",
  borderColor: "rgba(41, 41, 41, 0.5)",
  "--hover-bg": "rgba(41, 41, 41, 0.9)",
  "--border": "rgba(255, 255, 255, 0.6)",
  "--gradient": "rgba(255, 255, 255, 0.3)",
  "--shadow-color": "rgba(41, 41, 41, 0.2)",
  boxShadow: "0 4px 5px 0px var(--shadow-color)",
  transition: "all 0.2s ease-in-out",
} as const;

type CtaTone = "blue" | "white" | "dark";

export const CTA_CLASS: Record<CtaTone, string> = {
  // Hero's GetStartedButton: `px-1 hover:scale-105` over the shared classes.
  blue: "inline-flex items-center justify-center overflow-hidden dark:bg-zinc-500 dark:text-white whitespace-nowrap text-sm font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50 relative bg-primary text-primary-foreground border border-primary/50 shadow-md before:absolute before:inset-0 before:border-t before:bg-gradient-to-b before:to-transparent cursor-pointer transition-transform active:scale-[0.96] subpixel-antialiased gap-2 h-10 py-2 rounded-xl px-1 before:rounded-xl duration-400 ease-out group shadow-black hover:scale-110 hover:bg-[color:var(--hover-bg)] before:border-[color:var(--border)] before:from-[color:var(--gradient)] hover:opacity-80",
  white:
    "before:hidden inline-flex items-center justify-center overflow-hidden dark:bg-zinc-500 dark:text-white whitespace-nowrap text-sm font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50 relative bg-primary text-primary-foreground hover:bg-primary/90 border border-primary/50 shadow-md before:absolute before:inset-0 before:border-t before:border-white/40 before:bg-gradient-to-b before:from-white/20 before:to-transparent cursor-pointer transition-transform active:scale-[0.96] subpixel-antialiased gap-2 h-10 py-2 rounded-xl px-1 before:rounded-xl duration-400 ease-out group shadow-black hover:scale-110",
  dark: "inline-flex items-center overflow-hidden dark:bg-zinc-500 dark:text-white whitespace-nowrap text-sm font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50 relative bg-primary text-primary-foreground border border-primary/50 shadow-md before:absolute before:inset-0 before:border-t before:bg-gradient-to-b before:to-transparent cursor-pointer transition-transform duration-200 active:scale-[0.96] subpixel-antialiased gap-2 h-10 px-4 py-2 w-full justify-center rounded-xl before:rounded-xl hover:scale-110 sm:w-auto hover:bg-[color:var(--hover-bg)] before:border-[color:var(--border)] before:from-[color:var(--gradient)] hover:opacity-80",
};

const CTA_STYLE: Record<CtaTone, Readonly<Record<string, string>>> = {
  blue: BLUE_STYLE,
  white: WHITE_STYLE,
  dark: DARK_STYLE,
};

/** `GetStartedButton`'s wrapper: a link, then the raised button. */
export const GetStartedButton = <M>(
  h: H<M>,
  options: {
    readonly href?: string;
    readonly tone: CtaTone;
    readonly className: string;
    readonly text: View.Content<M, never> | string;
  },
): View.Content<M, never> =>
  h.div
    .class("relative z-2 flex flex-col items-center gap-4 group")
    .children(
      h.a
        .attr("href", options.href ?? "/signup")
        .children(
          h.button
            .class(options.className)
            .style(CTA_STYLE[options.tone])
            .children(h.span.class("px-3").children(options.text)),
        ),
    );

export const SignedUpCta = <M>(
  h: H<M>,
  options: {
    readonly tone: CtaTone;
    readonly className: string;
    readonly text: string;
    readonly href?: string;
  },
): View.Content<M, never> =>
  GetStartedButton(h, {
    tone: options.tone,
    className: options.className,
    text: options.text,
    ...(options.href === undefined ? {} : { href: options.href }),
  });
