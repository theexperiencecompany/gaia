import type { View } from "@effect/ui";
import type { DashboardH, DashboardMessage } from "./dashboard.types";
import { glyph, SHADCN_ICON_BUTTON } from "./dashboardUi";

// ---------------------------------------------------------------------------
// The inert composer
// ---------------------------------------------------------------------------

const composerToolbarButton = (
  h: DashboardH,
  extraClass: string,
  label: string,
  icon: View.Content<typeof DashboardMessage.Type, never>,
  dot: boolean,
) =>
  h.button
    .attr("type", "button")
    .attr("aria-label", label)
    .class(`${SHADCN_ICON_BUTTON} ${extraClass}`)
    .children(
      icon,
      dot
        ? h.span
            .attr("aria-hidden", "true")
            .class(
              "absolute -top-0 -right-0 h-2 w-2 rounded-full bg-primary opacity-0 transition",
            )
        : null,
    );

export const DummyComposer = (h: DashboardH) =>
  h.div.class("flex w-full max-w-none flex-col mx-0 items-stretch").children(
    h.div.class("searchbar_container relative w-full pb-1").children(
      h.div.class("searchbar absolute bottom-full z-200 -mb-3 w-full max-w-lg"),
      h.div
        .class("relative z-2 w-full rounded-3xl bg-zinc-800 px-1 pt-1 pb-2")
        .children(
          h.form
            .attr("aria-label", "Demo chat input - not a real form submission")
            .attr("data-demo", "true")
            .children(
              h.div
                .class("group flex flex-col w-full")
                .children(
                  h.div
                    .class(
                      "relative w-full inline-flex tap-highlight-transparent flex-row items-center gap-3 bg-default-100 data-[hover=true]:bg-zinc-800 px-3 shadow-none h-12 min-h-12 rounded-large !h-auto py-2",
                    )
                    .children(
                      h.div
                        .class(
                          "inline-flex w-full h-full box-border group-data-[has-label=true]:items-start items-center",
                        )
                        .children(
                          h.textarea
                            .attr("placeholder", "What can I do for you today?")
                            .attr("rows", "1")
                            .attr("data-hide-scroll", "true")
                            .class(
                              "w-full bg-transparent !outline-solid outline-transparent placeholder:text-foreground-500 focus-visible:outline-solid outline-transparent text-medium font-light dark:autofill:[-webkit-text-fill-color:hsl(var(--heroui-foreground))] [&::-ms-reveal]:hidden field-sizing-content max-h-[calc(13*1.5rem)]",
                            )
                            .style({ resize: "none" }),
                          h.div
                            .class(
                              "flex items-center gap-1 text-xs text-nowrap text-foreground-500",
                            )
                            .children(
                              h.kbd
                                .class(
                                  "px-1.5 py-0.5 inline-flex space-x-0.5 items-center font-sans font-normal text-center text-small shadow-small bg-zinc-700 text-foreground-600 rounded-small",
                                )
                                .children(h.span().children("/")),
                              "for tools",
                            ),
                        ),
                    ),
                ),
            ),
          h.div.class("flex items-center justify-between px-2 pt-1").children(
            h.div
              .class("flex items-center justify-start gap-2")
              .children(
                composerToolbarButton(
                  h,
                  "group relative h-9 w-9 rounded-full border-none bg-zinc-700 p-0 hover:bg-zinc-600/90",
                  "Add context or attach files",
                  glyph(
                    h,
                    "PlusSign",
                    "min-h-[23px] min-w-[23px] text-zinc-400!",
                  ),
                  true,
                ),
                composerToolbarButton(
                  h,
                  "group w- relative h-9 rounded-full border-none bg-zinc-700 p-0 text-zinc-400 hover:bg-zinc-600/90",
                  "Browse all tools",
                  glyph(h, "Tools", "min-h-[23px] min-w-[23px]", 30, 30),
                  false,
                ),
              ),
            h.button
              .attr("type", "submit")
              .attr("aria-label", "Send message")
              .attr("disabled", "")
              .class(
                `${SHADCN_ICON_BUTTON} h-9 w-9 rounded-full bg-primary p-0 text-xl text-primary-foreground hover:bg-primary/90 disabled:opacity-50`,
              )
              .children(glyph(h, "ArrowUp02", "min-h-5 min-w-5", 40, 40)),
          ),
        ),
    ),
  );
