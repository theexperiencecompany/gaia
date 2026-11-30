import { MailGlyph } from "./icons";
import type { MailH } from "./mail.types";
import { type EmailSummary, formatTime } from "./mailData";

// HeroUI Button base + size sm + isIconOnly, computed from the theme.
const BUTTON_BASE =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none outline-solid outline-transparent select-none whitespace-nowrap subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none";

const ICON_BUTTON_SM = `${BUTTON_BASE} px-0 !gap-0 text-tiny gap-2 rounded-small min-w-8 w-8 h-8`;

export const TOOLBAR_DEFAULT = `${ICON_BUTTON_SM} bg-transparent text-default-foreground hover:bg-default/40`;
export const TOOLBAR_WARNING = `${ICON_BUTTON_SM} bg-transparent text-warning hover:bg-warning/20`;
export const TOOLBAR_DANGER = `${ICON_BUTTON_SM} bg-transparent text-danger hover:bg-danger/20`;

// HeroUI Button size="sm" color="default" variant="flat".
export const CLEAR_SELECTION_BUTTON = `${BUTTON_BASE} px-3 min-w-16 h-8 text-tiny gap-2 rounded-small bg-default/40 text-default-700 hover:opacity-hover`;

// HeroUI Button color="primary" variant="flat" at the default size.
export const RETRY_BUTTON = `${BUTTON_BASE} px-4 min-w-20 h-10 text-small gap-2 rounded-medium bg-primary/20 text-primary-600 hover:opacity-hover`;

// HeroUI Button color="primary" form the reader header and thread footer.
export const BUTTON_SOLID_PRIMARY = `${BUTTON_BASE} px-4 min-w-20 h-10 text-small gap-2 rounded-medium [&>svg]:max-w-[theme(spacing.8)] bg-primary text-primary-foreground hover:opacity-hover`;
export const BUTTON_FLAT_PRIMARY = `${BUTTON_BASE} px-4 min-w-20 h-10 text-small gap-2 rounded-medium [&>svg]:max-w-[theme(spacing.8)] bg-primary/20 text-primary-600 hover:opacity-hover`;
export const BUTTON_FLAT_PRIMARY_SM = `${BUTTON_BASE} px-3 min-w-16 h-8 text-tiny gap-2 rounded-small [&>svg]:max-w-[theme(spacing.8)] bg-primary/20 text-primary-600 hover:opacity-hover`;

/** GAIA's logo spinner, the React page's loading state. */
export const MailSpinner = (h: MailH) =>
  h.div
    .class("animate-spin")
    .children(
      h.img
        .attr("alt", "GAIA Logo")
        .attr("src", "/images/logos/logo.webp")
        .attr("width", "30")
        .attr("height", "30"),
    );

export const SectionHeader = (
  h: MailH,
  label: string,
  top: number,
  itemSize: number,
) =>
  h.div
    .class(
      "relative flex h-full w-full items-center px-4 text-sm text-foreground/70 backdrop-blur-xs sm:px-1",
    )
    .style({
      position: "absolute",
      left: "0",
      top: `${top}px`,
      height: `${itemSize}px`,
      width: "100%",
    })
    .children(
      label,
      h.div.class(
        "absolute bottom-4 h-[1px] w-full border-none bg-white/20 outline-hidden sm:bottom-2",
      ),
    );

export const TimeCell = (h: MailH, email: EmailSummary, hasAnalysis: boolean) =>
  h.div
    .class(
      "col-span-1 mt-1 flex min-h-fit items-center gap-2 text-right text-sm opacity-50 sm:mt-0",
    )
    .children(
      hasAnalysis
        ? h.div.class("flex items-center justify-center").children(
            MailGlyph(h, "Sparkles", {
              size: 16,
              fill: "#00bbff",
              className: "drop-shadow-md",
            }),
          )
        : null,
      formatTime(email.time),
    );
