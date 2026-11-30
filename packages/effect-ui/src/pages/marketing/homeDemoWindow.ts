import type { View } from "@effect/ui";
import type { H } from "@effect/ui/html/Html";
import { HomeGlyph } from "./homeGlyph";

// ---------------------------------------------------------------------------
// The home demo window (hero)
// ---------------------------------------------------------------------------

const NAV_ITEMS = [
  { label: "Tasks", glyph: "CheckListIcon" as const },
  { label: "Integrations", glyph: "ConnectIcon" as const },
  { label: "Workflows", glyph: "ZapIcon" as const },
  { label: "Chats", glyph: "MessageMultiple02Icon" as const },
];

const CHAT_GROUPS = [
  {
    group: "Today",
    tabs: [
      { label: "HN + email digest", active: true },
      { label: "Plan my week", active: false },
    ],
  },
  {
    group: "Yesterday",
    tabs: [
      { label: "Summarize inbox", active: false },
      { label: "Draft investor update", active: false },
    ],
  },
  {
    group: "Last 30 days",
    tabs: [
      { label: "Book flight tickets", active: false },
      { label: "Weekly retrospective", active: false },
      { label: "Research competitors", active: false },
    ],
  },
];

const SIDEBAR_BUTTON =
  "flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-sm transition-colors";
const SIDEBAR_NAV_ICON = "flex w-4.25 min-w-4.25 items-center justify-center";
const CHAT_TAB_BUTTON =
  "z-0 group relative inline-flex items-center box-border appearance-none select-none whitespace-nowrap subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 min-w-16 h-8 gap-2 rounded-small [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none w-full justify-start px-2 text-sm font-light";

const AccordionItem = <M>(
  h: H<M>,
  group: string,
  tabs: readonly { readonly label: string; readonly active: boolean }[],
): View.Content<M, never> => {
  const id = group.toLowerCase().replace(/[^a-z0-9]+/g, "-");
  return h.div
    .key(group)
    .class(
      "my-1 flex min-h-fit w-full flex-col items-start justify-start overflow-hidden border-none border-b py-1",
    )
    .attr("data-orientation", "vertical")
    .attr("data-state", "open")
    .children(
      h.h2
        .class("flex w-full")
        .attr("data-orientation", "vertical")
        .attr("data-state", "open")
        .children(
          h.button
            .attr("type", "button")
            .attr("data-state", "open")
            .attr("data-orientation", "vertical")
            .attr("aria-expanded", "true")
            .attr("aria-controls", `demo-accordion-${id}`)
            .attr("id", `demo-accordion-trigger-${id}`)
            .class(
              "flex flex-1 cursor-pointer items-center justify-between py-4 transition-all [&[data-state=open]>svg]:rotate-0 min-h-7 w-full px-2 pb-1 pt-0 text-xs font-normal text-zinc-600 hover:text-zinc-600 hover:no-underline",
            )
            .children(
              group,
              h.svg
                .attr("xmlns", "http://www.w3.org/2000/svg")
                .attr("width", "24")
                .attr("height", "24")
                .attr("viewBox", "0 0 24 24")
                .attr("fill", "none")
                .attr("stroke", "currentColor")
                .attr("stroke-width", "2")
                .attr("stroke-linecap", "round")
                .attr("stroke-linejoin", "round")
                .class(
                  "h-4 w-4 shrink-0 rotate-180 transition-transform duration-200",
                )
                .children(
                  h.el("title").children("Chevron Down"),
                  h.path.attr("d", "m6 9 6 6 6-6"),
                ),
            ),
        ),
      h.div
        .class(
          "w-full overflow-hidden text-sm transition-all data-[state=closed]:animate-accordion-up data-[state=open]:animate-accordion-down",
        )
        .attr("data-state", "open")
        .attr("data-orientation", "vertical")
        .attr("role", "region")
        .attr("aria-labelledby", `demo-accordion-trigger-${id}`)
        .attr("id", `demo-accordion-${id}`)
        .children(
          h.div.class("pt-0 pb-4 w-full p-0!").children(
            h.div.class("flex w-full flex-col gap-1").children(
              tabs.map((tab) =>
                h.div
                  .key(tab.label)
                  .class("relative z-0 flex")
                  .children(
                    h.button
                      .attr("type", "button")
                      .class(
                        `${CHAT_TAB_BUTTON} ${tab.active ? "text-zinc-300 bg-default/40" : "text-zinc-400 hover:text-zinc-300 bg-transparent"}`,
                      )
                      .children(h.span.class("truncate").children(tab.label)),
                    h.div.class("absolute right-0").children(
                      h.button
                        .attr("type", "button")
                        .attr("aria-label", "Chat options")
                        .class(
                          "flex h-8 w-8 shrink-0 items-center justify-center rounded-md text-zinc-400 hover:bg-zinc-700 hover:text-white",
                        )
                        .children(
                          HomeGlyph(
                            h,
                            "MoreVerticalIcon",
                            16,
                            "transition-all opacity-0",
                          ),
                        ),
                    ),
                  ),
              ),
            ),
          ),
        ),
    );
};

export const DemoWindow = <M>(
  h: H<M>,
  options: { readonly useCaseLabels: readonly string[] },
): View.Content<M, never> =>
  h.div.class("relative flex w-full flex-col items-center").children(
    h.div
      .class(
        "overflow-hidden rounded-3xl h-[600px] sm:h-[720px] w-[95vw] sm:w-[85vw] transition-[opacity,transform] duration-500 ease-out opacity-100 translate-y-0 scale-100",
      )
      .attr("style", "--color-primary-bg:#111111")
      .children(
        h.div
          .class("flex h-9 shrink-0 items-center gap-1.5 px-4")
          .attr("style", "background-color:#1a1a1a")
          .children(
            h.div.class(
              "h-3 w-3 cursor-pointer rounded-full bg-zinc-700 transition-colors hover:bg-red-500",
            ),
            h.div.class(
              "h-3 w-3 cursor-pointer rounded-full bg-zinc-700 transition-colors hover:bg-yellow-400",
            ),
            h.div.class(
              "h-3 w-3 cursor-pointer rounded-full bg-zinc-700 transition-colors hover:bg-green-500",
            ),
            h.div
              .class("flex justify-center flex-1")
              .children(
                h.a
                  .class(
                    "ml-4 w-fit py-1.5 text-center text-xs text-zinc-500 hover:text-primary",
                  )
                  .attr("target", "_blank")
                  .attr("rel", "noopener noreferrer")
                  .attr("href", "https://heygaia.io")
                  .children("GAIA: heygaia.io"),
              ),
          ),
        h.div
          .class("flex h-full")
          .attr("style", "height:calc(100% - 36px)")
          .children(
            h.div
              .class(
                "relative flex shrink-0 flex-col overflow-hidden backdrop-blur-2xl w-0 opacity-0 lg:w-60 lg:opacity-100",
              )
              .attr("style", "background-color:#1a1a1abb")
              .children(
                h.div
                  .class("flex h-full w-60 flex-col")
                  .attr("style", "width:240px")
                  .children(
                    h.div.class("flex items-center px-2 py-2").children(
                      h.a
                        .attr("href", "/")
                        .class(
                          "z-0 group relative justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 min-w-16 h-8 text-tiny rounded-medium [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none bg-transparent text-default-foreground data-[hover=true]:bg-default/40 group flex items-center gap-2 px-1",
                        )
                        .children(
                          h.div
                            .class(
                              "transition-transform duration-200 hover:scale-[1.02]",
                            )
                            .children(
                              h.img
                                .attr(
                                  "src",
                                  "/images/logos/text_w_logo_white.webp",
                                )
                                .attr("alt", "GAIA Logo")
                                .attr("width", "80")
                                .attr("height", "24")
                                .attr("class", "object-contain"),
                            ),
                        ),
                    ),
                    h.div
                      .class("flex flex-1 flex-col overflow-hidden px-2")
                      .children(
                        h.div.class("space-y-1 overflow-hidden").children(
                          h.div.class("flex w-full flex-col gap-0.5").children(
                            NAV_ITEMS.map((item) => {
                              const active = item.label === "Chats";
                              return h.button
                                .key(item.label)
                                .attr("type", "button")
                                .class(
                                  `${SIDEBAR_BUTTON} ${active ? "bg-zinc-800 text-zinc-300" : "text-zinc-400 hover:bg-zinc-800/50 hover:text-zinc-300"} cursor-pointer`,
                                )
                                .children(
                                  h.div
                                    .class(SIDEBAR_NAV_ICON)
                                    .children(HomeGlyph(h, item.glyph, 18)),
                                  h.span
                                    .class(
                                      "w-[calc(100%-45px)] max-w-50 truncate text-left",
                                    )
                                    .children(item.label),
                                );
                            }),
                          ),
                          h.div.class("flex w-full justify-center").children(
                            h.button
                              .attr("type", "button")
                              .class(
                                "z-0 group relative items-center box-border appearance-none select-none whitespace-nowrap subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 px-3 min-w-16 h-8 gap-2 rounded-small w-full [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none bg-primary/20 data-[hover=true]:opacity-hover mb-4 mt-1 flex justify-start text-sm font-medium text-primary",
                              )
                              .children(
                                HomeGlyph(h, "BubbleChatAddIcon", 18),
                                "New Chat",
                              ),
                          ),
                        ),
                        h.div.class("flex-1 overflow-y-auto").children(
                          h.div
                            .class("w-full p-0")
                            .attr("data-orientation", "vertical")
                            .children(
                              CHAT_GROUPS.map(({ group, tabs }) =>
                                AccordionItem(h, group, tabs),
                              ),
                            ),
                        ),
                      ),
                    h.div.class("p-2 px-3 pb-3").children(
                      h.button
                        .attr("type", "button")
                        .class(
                          "flex w-full items-center justify-between gap-3 rounded-2xl bg-transparent px-2 py-1 transition-colors hover:bg-zinc-800 cursor-pointer",
                        )
                        .children(
                          h.div
                            .class("flex items-center gap-2.5")
                            .children(
                              h.span
                                .attr("data-slot", "avatar")
                                .class(
                                  "relative flex size-7 shrink-0 overflow-hidden rounded-full bg-black",
                                )
                                .children(
                                  h.img
                                    .attr("data-slot", "avatar-image")
                                    .attr(
                                      "src",
                                      "https://avatars.githubusercontent.com/u/64796509?v=3&s=56",
                                    )
                                    .attr("alt", "")
                                    .class("aspect-square size-full"),
                                ),
                              h.div
                                .class("flex flex-col items-start space-y-1")
                                .children(
                                  h.span
                                    .class("text-sm font-medium text-zinc-200")
                                    .children("Aryan Randeriya"),
                                  h.span
                                    .class("text-xs text-zinc-400")
                                    .children("GAIA Pro"),
                                ),
                            ),
                          h.svg
                            .attr("xmlns", "http://www.w3.org/2000/svg")
                            .attr("viewBox", "0 0 24 24")
                            .attr("fill", "none")
                            .attr("stroke", "currentColor")
                            .attr("stroke-width", "2")
                            .attr("stroke-linecap", "round")
                            .attr("stroke-linejoin", "round")
                            .class("shrink-0 text-zinc-500")
                            .attr("width", "16")
                            .attr("height", "16")
                            .children(
                              h.el("title").children("Chevrons up down"),
                              h.path.attr("d", "m7 15 5 5 5-5"),
                              h.path.attr("d", "m7 9 5-5 5 5"),
                            ),
                        ),
                    ),
                  ),
              ),
            h.div
              .class("relative flex min-w-0 flex-1 flex-col")
              .attr("style", "background-color:#111111")
              .children(
                h.div
                  .class("flex h-11 shrink-0 items-center justify-between px-3")
                  .children(
                    h.div.class("flex items-center gap-1").children(
                      h.button
                        .attr("type", "button")
                        .attr("aria-label", "Toggle sidebar")
                        .class(
                          "flex h-8 w-8 cursor-pointer items-center justify-center rounded-lg text-zinc-400 transition-colors hover:text-primary",
                        )
                        .children(
                          HomeGlyph(h, "SidebarLeft01Icon", 20, "h-5 w-5"),
                        ),
                    ),
                    h.div.class("flex items-center").children(
                      [
                        { glyph: "SearchIcon" as const, label: "Search" },
                        { glyph: "PinIcon" as const, label: "Pins" },
                        {
                          glyph: "BubbleChatAddIcon" as const,
                          label: "New Chat",
                        },
                      ].map(({ glyph, label }) =>
                        h.button
                          .key(label)
                          .attr("type", "button")
                          .attr("aria-label", label)
                          .class(
                            "flex h-8 w-8 cursor-pointer items-center justify-center rounded-lg text-zinc-400 transition-colors hover:text-primary",
                          )
                          .children(HomeGlyph(h, glyph, 20, "h-5 w-5")),
                      ),
                      h.button
                        .attr("type", "button")
                        .attr("aria-label", "Notifications")
                        .class(
                          "relative flex h-8 w-8 items-center justify-center rounded-lg text-zinc-400 transition-colors hover:text-primary",
                        )
                        .children(
                          HomeGlyph(h, "NotificationIcon", 20, "h-5 w-5"),
                          h.span.class(
                            "absolute right-1.5 top-1.5 h-1.5 w-1.5 rounded-full bg-primary",
                          ),
                        ),
                    ),
                  ),
                h.div
                  .class("flex-1 overflow-y-auto px-4 py-3")
                  .children(h.div.class("mx-auto w-full max-w-2xl")),
                h.div
                  .class("relative shrink-0 px-4 pb-4 w-full")
                  .children(DemoComposer(h)),
              ),
          ),
      ),
    h.div
      .class(
        "relative mt-6 flex w-full flex-wrap items-center justify-end sm:justify-between gap-2 max-w-7xl px-4 sm:px-6 transition-[opacity,transform] duration-[400ms] ease-out opacity-100 translate-y-0",
      )
      .children(
        h.div.class("hidden sm:block"),
        h.div
          .class("flex flex-wrap items-center justify-center gap-2")
          .children(
            options.useCaseLabels.map((label, index) =>
              h.div
                .key(label)
                .class(
                  index === 0
                    ? "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-2 h-8 text-medium rounded-full shadow-lg shadow-default/50 bg-default text-default-foreground cursor-pointer select-none"
                    : "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-2 h-8 text-medium rounded-full bg-default/40 text-default-700 cursor-pointer select-none",
                )
                .children(
                  h.span
                    .class("flex-1 text-inherit font-normal px-2")
                    .children(label),
                ),
            ),
          ),
        h.button
          .attr("type", "button")
          .attr("aria-label", "Retry")
          .attr("title", "Replay demo")
          .class(
            "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 text-small gap-2 rounded-full px-0 !gap-0 transition-transform-colors-opacity motion-reduce:transition-none bg-default/40 text-default-700 min-w-10 w-10 h-10 data-[hover=true]:opacity-hover",
          )
          .children(HomeGlyph(h, "RedoIcon", 20)),
      ),
  );

// `input({ variant: "flat", color: "default", size: "lg", radius: "md" })`
// for a Textarea with minRows=1, merged with DummyComposer's classNames.
const COMPOSER_FIELD =
  "w-full bg-transparent !outline-solid placeholder:text-foreground-500 focus-visible:outline-solid outline-transparent data-[has-start-content=true]:ps-1.5 data-[has-end-content=true]:pe-1.5 data-[type=color]:rounded-none file:cursor-pointer file:bg-transparent file:border-0 autofill:bg-transparent bg-clip-text dark:autofill:[-webkit-text-fill-color:hsl(var(--heroui-foreground))] [&::-ms-reveal]:hidden text-medium resize-none data-[hide-scroll=true]:scrollbar-hide group-data-[has-value=true]:text-default-foreground pt-0 transition-height !duration-100 motion-reduce:transition-none font-light";
const COMPOSER_WRAPPER =
  "relative w-full inline-flex tap-highlight-transparent bg-default-100 group-data-[focus=true]:bg-default-100 min-h-12 rounded-medium flex-col items-start justify-center !h-auto transition-background motion-reduce:transition-none !duration-150 outline-solid outline-transparent group-data-[focus-visible=true]:z-10 group-data-[focus-visible=true]:ring-2 group-data-[focus-visible=true]:ring-offset-background group-data-[focus-visible=true]:ring-offset-0 h-16 py-2.5 gap-0 px-3 data-[hover=true]:bg-zinc-800 group-data-[focus-visible=true]:ring-zinc-800 shadow-none";
const COMPOSER_INNER =
  "inline-flex w-full h-full box-border group-data-[has-label=true]:items-start pb-0.5 items-center";
const COMPOSER_KBD =
  "px-1.5 py-0.5 inline-flex space-x-0.5 rtl:space-x-reverse items-center font-sans font-normal text-center text-small shadow-small text-foreground-600 rounded-small bg-zinc-700";

/**
 * `DummyComposer` at rest: HeroUI's Textarea with an empty value, its
 * placeholder and the `/` kbd hint, then the toolbar. React autofocuses the
 * textarea once its section is near the viewport, so the wrapper paints the
 * focus-visible ring from data attributes; focusing the real textarea here
 * would scroll the page down to the demo on load.
 */
const DemoComposer = <M>(h: H<M>): View.Content<M, never> =>
  h.div.class("mx-auto flex w-full max-w-7xl flex-col items-center").children(
    h.div.class("searchbar_container relative w-full pb-1").children(
      h.div
        .class("searchbar absolute bottom-full z-200 -mb-3 w-full max-w-lg")
        .children(h.div),
      h.div
        .class("relative z-2 rounded-3xl bg-zinc-800 px-1 pt-1 pb-2 searchbar")
        .children(
          h.form
            .attr("aria-label", "Demo chat input - not a real form submission")
            .attr("data-demo", "true")
            .children(
              h.div
                .attr("data-slot", "base")
                .attr("data-filled", "true")
                .attr("data-filled-within", "true")
                .attr("data-focus", "true")
                .attr("data-focus-within", "true")
                .attr("data-focus-visible", "true")
                .attr("data-has-helper", "false")
                .attr("data-has-label", "false")
                .class("group flex flex-col data-[hidden=true]:hidden w-full")
                .children(
                  h.div
                    .attr("data-slot", "input-wrapper")
                    .attr("data-focus", "true")
                    .attr("data-focus-visible", "true")
                    .class(COMPOSER_WRAPPER)
                    .style({ cursor: "text" })
                    .children(
                      h.div
                        .attr("data-slot", "inner-wrapper")
                        .class(COMPOSER_INNER)
                        .children(
                          h.textarea
                            .attr("data-slot", "input")
                            .attr("data-filled-within", "true")
                            .attr("data-has-end-content", "true")
                            .attr("data-type", "text")
                            .attr("placeholder", "What can I do for you today?")
                            .attr("rows", "1")
                            .value("")
                            .class(COMPOSER_FIELD)
                            .style({ height: "24px", overflowY: "hidden" }),
                          h.div
                            .class(
                              "flex items-center gap-1 text-xs text-nowrap text-foreground-500",
                            )
                            .children(
                              h.kbd
                                .class(COMPOSER_KBD)
                                .children(h.span.children("/")),
                              "for tools",
                            ),
                        ),
                    ),
                ),
            ),
          h.div.class("flex items-center justify-between px-2 pt-1").children(
            h.div.class("flex items-center justify-start gap-2").children(
              h.button
                .attr("aria-label", "Add context or attach files")
                .class(
                  "inline-flex items-center active:scale-95 transition-all! duration-300 justify-center gap-2 whitespace-nowrap text-sm font-medium transition-all disabled:pointer-events-none disabled:opacity-50 [&_svg]:pointer-events-none [&_svg:not([class*='size-'])]:size-4 shrink-0 [&_svg]:shrink-0 outline-none focus-visible:border-ring focus-visible:ring-ring/50 focus-visible:ring-[3px] aria-invalid:ring-destructive/20 dark:aria-invalid:ring-destructive/40 aria-invalid:border-destructive size-9 group relative h-9 w-9 rounded-full border-none bg-zinc-700 p-0 hover:bg-zinc-600/90 cursor-pointer",
                )
                .children(
                  HomeGlyph(
                    h,
                    "PlusSignIcon",
                    24,
                    "min-h-[23px] min-w-[23px] text-zinc-400!",
                  ),
                  h.span
                    .attr("aria-hidden", "true")
                    .class(
                      "absolute -top-0 -right-0 h-2 w-2 rounded-full bg-primary opacity-0 transition",
                    ),
                ),
              h.button
                .attr("aria-label", "Browse all tools")
                .class(
                  "inline-flex items-center active:scale-95 transition-all! duration-300 justify-center gap-2 whitespace-nowrap text-sm font-medium transition-all disabled:pointer-events-none disabled:opacity-50 [&_svg]:pointer-events-none [&_svg:not([class*='size-'])]:size-4 shrink-0 [&_svg]:shrink-0 outline-none focus-visible:border-ring focus-visible:ring-ring/50 focus-visible:ring-[3px] aria-invalid:ring-destructive/20 dark:aria-invalid:ring-destructive/40 aria-invalid:border-destructive size-9 group w- relative h-9 rounded-full border-none bg-zinc-700 p-0 text-zinc-400 hover:bg-zinc-600/90 cursor-pointer",
                )
                .children(
                  HomeGlyph(h, "ToolsIcon", 30, "min-h-[23px] min-w-[23px]"),
                ),
            ),
            h.button
              .attr("type", "submit")
              .attr("aria-label", "Send message")
              .disabled(true)
              .class(
                "inline-flex items-center active:scale-95 transition-all! duration-300 justify-center gap-2 whitespace-nowrap font-medium transition-all disabled:pointer-events-none [&_svg]:pointer-events-none [&_svg:not([class*='size-'])]:size-4 shrink-0 [&_svg]:shrink-0 outline-none focus-visible:border-ring focus-visible:ring-ring/50 focus-visible:ring-[3px] aria-invalid:ring-destructive/20 dark:aria-invalid:ring-destructive/40 aria-invalid:border-destructive size-9 h-9 w-9 rounded-full bg-primary p-0 text-xl hover:bg-primary/90 disabled:opacity-50 cursor-pointer",
              )
              .children(HomeGlyph(h, "ArrowUp02Icon", 40, "min-h-5 min-w-5")),
          ),
        ),
    ),
  );
