import type { View } from "@effect/ui";
import { Component, Mount, UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Effect, Schema, Stream } from "effect";
import { UtilityIcon } from "./utilityIcons";

/**
 * `/cli`, ported 1:1 from
 * `apps/web/src/app/[locale]/(landing)/cli/InstallPageClient.tsx`, plus the
 * four components it composes: `SectionHeader.tsx` (the settled frame of its
 * scroll-in animation), `NumberedSteps.tsx`, `FAQAccordion.tsx` and
 * `CopyButton.tsx`.
 *
 * The React page is static copy around one local control: the install-method
 * tabs. The Effect page keeps that control, with the same default selection and
 * the same four panels, and measures the selected underline exactly as HeroUI's
 * cursor does.
 *
 * The gaps, all in the route report:
 * - Copying is painted, not wired: the code lines and their copy buttons keep
 *   their resting box, and nothing reaches the clipboard (no "Copied!" state).
 * - `SectionHeader`'s `motion` entrance is not ported; the page renders the
 *   settled frame (opacity 1, no translate). On the gate, the section has to
 *   have been scrolled into view for React to paint the same frame.
 * - The React page's analytics are not ported.
 *
 * `next/image` is replaced by plain `<img>` at the same `src`, `width`,
 * `height`, `sizes` and class, and `next/link` by the `<a href>` it renders.
 */

// ---------------------------------------------------------------------------
// Props
// ---------------------------------------------------------------------------

const FaqItem = Schema.Struct({
  question: Schema.String,
  answer: Schema.String,
});

const Requirement = Schema.Struct({
  label: Schema.String,
  detail: Schema.String,
});

const InstallCommands = Schema.Struct({
  npm: Schema.String,
  pnpm: Schema.String,
  bun: Schema.String,
});

const CliProps = Schema.Struct({
  installCommands: InstallCommands,
  faqs: Schema.Array(FaqItem),
  requirements: Schema.Array(Requirement),
  selfHostDocsUrl: Schema.String,
  cliReferenceUrl: Schema.String,
  repoUrl: Schema.String,
});

export type CliProps = typeof CliProps.Type;

const INSTALLER_COMMAND = "curl -fsSL https://heygaia.io/install.sh | sh";

const INSTALL_TABS = ["installer", "npm", "pnpm", "bun"] as const;

type InstallTabKey = (typeof INSTALL_TABS)[number];

// ---------------------------------------------------------------------------
// Model
// ---------------------------------------------------------------------------

const CliModel = Schema.Struct({
  tab: Schema.Literals(INSTALL_TABS),
});

export type CliModel = typeof CliModel.Type;

export const CliMessage = UiSchema.TaggedEnum({
  SelectedTab: { tab: Schema.Literals(INSTALL_TABS) },
});

type CliH = H<typeof CliMessage.Type>;

type CliContent = View.Content<typeof CliMessage.Type, never>;

// ---------------------------------------------------------------------------
// HeroUI classes
// ---------------------------------------------------------------------------

const BUTTON_BASE =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2";
const BUTTON_PRIMARY =
  `${BUTTON_BASE} px-4 min-w-20 h-10 text-small gap-2 rounded-medium [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none bg-primary text-primary-foreground data-[hover=true]:opacity-hover`;
const BUTTON_BORDERED =
  `${BUTTON_BASE} border-medium px-4 min-w-20 h-10 text-small gap-2 rounded-medium [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none bg-transparent border-default text-foreground data-[hover=true]:opacity-hover`;
const BUTTON_LIGHT =
  `${BUTTON_BASE} px-4 min-w-20 h-10 text-small gap-2 rounded-medium [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none bg-transparent text-default-foreground data-[hover=true]:bg-default/40`;
// `CopyButton`: `isIconOnly variant="flat" size="sm"`.
const BUTTON_ICON_SM =
  `${BUTTON_BASE} text-tiny gap-2 rounded-small px-0 !gap-0 transition-transform-colors-opacity motion-reduce:transition-none bg-default/40 text-default-700 min-w-8 w-8 h-8 data-[hover=true]:opacity-hover`;

// `tabs({ variant: "underlined", color: "primary", classNames: { base: "pb-0 mb-0", panel: "pt-3" } })`.
const TABS_BASE = "inline-flex pb-0 mb-0";
const TAB_LIST =
  "relative flex p-1 h-fit gap-2 items-center flex-nowrap overflow-x-scroll scrollbar-hide bg-transparent dark:bg-transparent rounded-none";
const TAB =
  "z-0 w-full px-3 py-1 flex group relative justify-center items-center cursor-pointer transition-opacity tap-highlight-transparent data-[disabled=true]:cursor-not-allowed data-[disabled=true]:opacity-30 data-[hover-unselected=true]:opacity-disabled outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 h-8 text-small rounded-none";
const TAB_CONTENT =
  "relative z-10 whitespace-nowrap transition-colors text-default-500 group-data-[selected=true]:text-primary";
const TAB_CURSOR =
  "absolute z-0 bg-white will-change-[transform,width,height] invisible data-[initialized=true]:visible data-[animated=true]:transition-[left,top,width,height] data-[animated=true]:duration-250 data-[animated=true]:ease-out h-[2px] w-[80%] bottom-0 shadow-[0_1px_0px_0_rgba(0,0,0,0.05)] bg-primary rounded-none";
const TAB_PANEL =
  "py-3 px-1 data-[inert=true]:hidden outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 pt-3";

// `accordion({ variant: "light", className: "p-0!" })` and `accordionItem`
// with the page's `classNames` for the title and content slots.
const ACCORDION = "px-2 w-full p-0!";
const ACCORDION_TRIGGER =
  "flex py-4 w-full h-full gap-3 items-center tap-highlight-transparent outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 transition-opacity";
const ACCORDION_INDICATOR =
  "text-default-400 transition-transform rotate-0 data-[open=true]:-rotate-90 rtl:-rotate-180 rtl:data-[open=true]:-rotate-90";
const ACCORDION_TITLE = "text-foreground text-lg font-medium";
const ACCORDION_CONTENT = "py-2 text-base text-zinc-400 font-light pb-4";

const PAGE = "relative flex min-h-screen w-full flex-col items-center";
const HERO_FRAME = "mx-auto mt-24 w-full max-w-4xl px-4 sm:mt-32 sm:px-6";
const HERO_IMAGE_BOX =
  "relative aspect-video w-full overflow-hidden rounded-4xl bg-zinc-900";
const HERO_SECTION =
  "relative z-10 mt-5 flex w-full max-w-5xl flex-col items-center gap-4 px-6";
const HERO_TITLE =
  "mt-8 text-center font-serif text-4xl font-medium text-white sm:text-7xl";
const HERO_COPY = "max-w-xl text-center text-lg text-zinc-400";
const STEPS_SECTION = "relative z-10 w-full max-w-3xl px-6 pt-20";
const QUESTIONS_TITLE =
  "mb-8 text-center font-serif text-4xl font-normal text-white sm:text-5xl";
const ACTIONS =
  "relative z-10 flex flex-wrap justify-center gap-4 px-6 pb-24 pt-12";

// `SectionHeader`'s settled frame.
const SECTION_HEADER = "flex flex-col items-center text-center";
const SECTION_LABEL =
  "mb-4 flex items-center gap-1.5 text-xs font-medium uppercase tracking-widest text-primary";
const SECTION_HEADLINE =
  "font-serif mb-5 max-w-5xl text-5xl font-normal text-white sm:text-5xl";
const SECTION_DESCRIPTION =
  "mb-4 max-w-2xl text-lg font-light leading-relaxed text-zinc-400";

// `NumberedSteps`.
const STEPS_LIST = "space-y-4 text-left";
const STEP = "flex items-start gap-4 rounded-2xl bg-zinc-800/60 p-5";
const STEP_BADGE =
  "flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-emerald-400/10 text-sm font-semibold text-emerald-400";
const STEP_BODY = "min-w-0 flex-1";
const STEP_NAME = "mb-1 text-base font-semibold text-white";
const STEP_TEXT = "text-sm leading-relaxed text-zinc-400";

const CODE_BLOCK =
  "relative flex items-center gap-2 rounded-2xl bg-zinc-900 p-1 px-4 hover:bg-zinc-800/80 transition-colors";
const INLINE_CODE = "rounded bg-zinc-800 px-2 py-1 text-sm text-primary";

// ---------------------------------------------------------------------------
// Pieces
// ---------------------------------------------------------------------------

/** The install tabs' underline: HeroUI measures the selected tab in JS. */
export const PositionTabCursor = Mount.make(
  "MarketingCli/PositionTabCursor",
  { args: { tab: Schema.String } },
  (node: HTMLElement, initial, changes) =>
    Stream.concat(Stream.make(initial), changes).pipe(
      Stream.runForEach(({ tab }) =>
        Effect.sync(() => {
          const selected = node.querySelector<HTMLElement>(
            `[data-key="${tab}"]`,
          );
          const cursor =
            node.querySelector<HTMLElement>('[data-slot="cursor"]');
          if (selected === null || cursor === null) return;
          cursor.style.left = `${selected.offsetLeft + selected.offsetWidth * 0.1}px`;
          cursor.style.top = `${selected.offsetTop + selected.offsetHeight - 2}px`;
          cursor.style.width = `${selected.offsetWidth * 0.8}px`;
          cursor.setAttribute("data-initialized", "true");
        }),
      ),
      Effect.as(Component.noop),
    ),
);

const InlineCode = (h: CliH, text: string) =>
  h.code.class(INLINE_CODE).children(text);

/** `CodeBlock`: the command, and the copy button React keeps at rest. */
const CodeBlock = (h: CliH, code: string): CliContent =>
  h.div
    .class(CODE_BLOCK)
    .children(
      h.button
        .class("flex-1 cursor-pointer text-left")
        .attr("type", "button")
        .children(h.code.class("text-sm text-primary").children(code)),
      h.button
        .class(BUTTON_ICON_SM)
        .attr("type", "button")
        .attr("tabindex", "0")
        .attr("aria-label", "Copy to clipboard")
        .attr("data-hover", "false")
        .attr("data-focus", "false")
        .attr("data-focus-visible", "false")
        .attr("data-disabled", "false")
        .attr("data-pressed", "false")
        .children(UtilityIcon(h, "Copy01Icon", 24, "h-4 w-4")),
    );

const TabHint = (h: CliH, tab: InstallTabKey): CliContent => {
  if (tab === "installer") {
    return h.p
      .class("text-sm text-zinc-400")
      .children(
        "Installs the GAIA CLI, then offers to run ",
        InlineCode(h, "gaia up"),
        ": it installs Docker if it's missing, downloads GAIA and starts it.",
      );
  }
  return h.p
    .class("text-sm text-zinc-400")
    .children(
      "Then run ",
      InlineCode(h, "gaia up"),
      " to download GAIA and start it.",
    );
};

const tabCode = (tab: InstallTabKey, props: CliProps): string => {
  switch (tab) {
    case "installer":
      return INSTALLER_COMMAND;
    case "npm":
      return props.installCommands.npm;
    case "pnpm":
      return props.installCommands.pnpm;
    case "bun":
      return props.installCommands.bun;
  }
};

const TAB_TITLES: Record<InstallTabKey, string> = {
  installer: "Installer",
  npm: "npm",
  pnpm: "pnpm",
  bun: "bun",
};

const InstallTabs = (h: CliH, model: CliModel, props: CliProps): CliContent =>
  h.div
    .class(TABS_BASE)
    .attr("data-slot", "base")
    .children(
      h.div
        .class(TAB_LIST)
        .attr("data-slot", "tabList")
        .attr("role", "tablist")
        .attr("aria-label", "Install methods")
        .attr("aria-orientation", "horizontal")
        .onMount(PositionTabCursor({ tab: model.tab }))
        .children(
          h.span
            .class(TAB_CURSOR)
            .attr("data-slot", "cursor")
            .attr("aria-hidden", "true"),
          INSTALL_TABS.map((tab) =>
            h.button
              .key(tab)
              .class(TAB)
              .attr("type", "button")
              .attr("data-key", tab)
              .attr("data-slot", "tab")
              .attr("role", "tab")
              .attr("id", `cli-tab-${tab}`)
              .attr("aria-controls", `cli-panel-${tab}`)
              .attr("aria-selected", model.tab === tab ? "true" : "false")
              .attr("tabindex", model.tab === tab ? "0" : "-1")
              .attr("data-selected", model.tab === tab ? "true" : "false")
              .attr("data-disabled", "false")
              .attr("data-focus", "false")
              .attr("data-focus-visible", "false")
              .attr("data-hover", "false")
              .attr("data-hover-unselected", "false")
              .attr("data-pressed", "false")
              .on("click", CliMessage.SelectedTab({ tab }))
              .children(
                h.div
                  .class(TAB_CONTENT)
                  .attr("data-slot", "tabContent")
                  .children(TAB_TITLES[tab]),
              ),
          ),
        ),
      INSTALL_TABS.map((tab) =>
        h.div
          .key(`${tab}-panel`)
          .class(TAB_PANEL)
          .attr("data-slot", "panel")
          .attr("role", "tabpanel")
          .attr("id", `cli-panel-${tab}`)
          .attr("aria-labelledby", `cli-tab-${tab}`)
          .attr("data-inert", model.tab === tab ? undefined : "true")
          .attr("inert", model.tab === tab ? undefined : "true")
          .children(
            h.div
              .class("flex flex-col space-y-3 py-1")
              .children(
                CodeBlock(h, tabCode(tab, props)),
                TabHint(h, tab),
              ),
          ),
      ),
    );

const SectionHeader = (h: CliH): CliContent =>
  h.div
    .class(SECTION_HEADER)
    .children(
      h.span.class(SECTION_LABEL).children("Self-hosting"),
      h.h2
        .class(SECTION_HEADLINE)
        .children("Three steps to a running GAIA"),
      h.p
        .class(SECTION_DESCRIPTION)
        .children("From a fresh machine to your assistant in the browser."),
      h.div.class("mb-10"),
    );

const NumberedSteps = (
  h: CliH,
  model: CliModel,
  props: CliProps,
): CliContent =>
  h.ol
    .class(STEPS_LIST)
    .children(
      h.li
        .class(STEP)
        .children(
          h.span.class(STEP_BADGE).children("1"),
          h.div
            .class(STEP_BODY)
            .children(
              h.h3.class(STEP_NAME).children("Check what you need"),
              h.div
                .class(STEP_TEXT)
                .children(
                  h.ul
                    .class("mt-2 space-y-2")
                    .children(
                      props.requirements.map((requirement) =>
                        h.li
                          .key(requirement.label)
                          .children(
                            h.span
                              .class("text-zinc-200")
                              .children(`${requirement.label}.`),
                            " ",
                            requirement.detail,
                          ),
                      ),
                    ),
                ),
            ),
        ),
      h.li
        .class(STEP)
        .children(
          h.span.class(STEP_BADGE).children("2"),
          h.div
            .class(STEP_BODY)
            .children(
              h.h3.class(STEP_NAME).children("Run one command"),
              h.div.class("mt-2").children(InstallTabs(h, model, props)),
            ),
        ),
      h.li
        .class(STEP)
        .children(
          h.span.class(STEP_BADGE).children("3"),
          h.div
            .class(STEP_BODY)
            .children(
              h.h3.class(STEP_NAME).children("Open GAIA and finish setup"),
              h.div
                .class("space-y-3")
                .children(
                  h.p.children(
                    "GAIA downloads into ",
                    InlineCode(h, "~/gaia"),
                    " and runs in Docker. Open ",
                    InlineCode(h, "http://localhost:3000/setup"),
                    ", create the admin account and pick your AI provider. Invite others by link from the Members page in Settings.",
                  ),
                  h.p.children(
                    "Keep it running with ",
                    InlineCode(h, "gaia update"),
                    ", ",
                    InlineCode(h, "gaia backup"),
                    " and ",
                    InlineCode(h, "gaia doctor"),
                    ". Every command is in the ",
                    h.a
                      .attr("href", props.cliReferenceUrl)
                      .attr("target", "_blank")
                      .attr("rel", "noopener noreferrer")
                      .class(
                        "text-zinc-200 underline underline-offset-4 hover:text-white",
                      )
                      .children("CLI reference"),
                    ".",
                  ),
                ),
            ),
        ),
    );

const Chevron = (h: CliH): CliContent =>
  h.svg
    .attr("aria-hidden", "true")
    .attr("fill", "none")
    .attr("height", "1em")
    .attr("role", "presentation")
    .attr("viewBox", "0 0 24 24")
    .attr("width", "1em")
    .children(
      h.path
        .attr("d", "M15.5 19l-7-7 7-7")
        .attr("stroke", "currentColor")
        .attr("stroke-linecap", "round")
        .attr("stroke-linejoin", "round")
        .attr("stroke-width", "1.5"),
    );

/**
 * `FAQAccordion`: first question open, every answer kept mounted, closed ones
 * collapsed to zero height (the `hidden` attribute here).
 */
const FaqAccordion = (h: CliH, props: CliProps): CliContent => {
  const rows: CliContent[] = [];
  props.faqs.forEach((faq, index) => {
    const isOpen = index === 0;
    const triggerId = `cli-faq-trigger-${index}`;
    const regionId = `cli-faq-region-${index}`;

    rows.push(
      h.div
        .key(faq.question)
        .attr("data-open", isOpen ? "true" : "false")
        .attr("data-disabled", "false")
        .attr("data-slot", "base")
        .attr("aria-label", faq.question)
        .children(
          h.h2
            .class("font-normal")
            .attr("data-open", isOpen ? "true" : "false")
            .attr("data-disabled", "false")
            .attr("data-slot", "heading")
            .children(
              h.button
                .class(ACCORDION_TRIGGER)
                .attr("type", "button")
                .attr("id", triggerId)
                .attr("aria-expanded", isOpen ? "true" : "false")
                .attr("aria-controls", regionId)
                .attr("data-open", isOpen ? "true" : "false")
                .attr("data-focus", "false")
                .attr("data-focus-visible", "false")
                .attr("data-disabled", "false")
                .attr("data-hover", "false")
                .attr("data-pressed", "false")
                .attr("data-slot", "trigger")
                .children(
                  h.div
                    .class("flex-1 flex flex-col text-start")
                    .attr("data-slot", "titleWrapper")
                    .children(
                      h.span
                        .class(ACCORDION_TITLE)
                        .attr("data-open", isOpen ? "true" : "false")
                        .attr("data-disabled", "false")
                        .attr("data-slot", "title")
                        .children(faq.question),
                    ),
                  h.span
                    .class(ACCORDION_INDICATOR)
                    .attr("aria-hidden", "true")
                    .attr("data-open", isOpen ? "true" : "false")
                    .attr("data-disabled", "false")
                    .attr("data-slot", "indicator")
                    .children(Chevron(h)),
                ),
            ),
          h.section.children(
            h.div
              .class(ACCORDION_CONTENT)
              .attr("hidden", isOpen ? undefined : "true")
              .attr("role", "region")
              .attr("id", regionId)
              .attr("aria-labelledby", triggerId)
              .attr("data-open", isOpen ? "true" : "false")
              .attr("data-disabled", "false")
              .attr("data-slot", "content")
              .children(h.span.class("select-text").children(faq.answer)),
          ),
        ),
    );
    if (index < props.faqs.length - 1) {
      rows.push(
        h.hr
          .key(`divider-${index}`)
          .class("shrink-0 bg-divider border-none w-full h-divider")
          .attr("role", "separator")
          .attr("data-orientation", "horizontal"),
      );
    }
  });

  return h.div
    .class(ACCORDION)
    .attr("data-orientation", "vertical")
    .children(rows);
};

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const CliPageDef = Html.component({
  name: "MarketingCliPage",
  props: CliProps,
  model: CliModel,
  message: CliMessage,
});

export const CliPageNoDeps = CliPageDef.make({
  init: () => ({ tab: "installer" }),

  update: {
    SelectedTab: ($, { tab }) => $.evolve({ tab }),
  },

  view: (h, model) =>
    h.div
      .class(PAGE)
      .children(
        h.div
          .class(HERO_FRAME)
          .children(
            h.div
              .class(HERO_IMAGE_BOX)
              .children(
                h.img
                  .attr("src", "/images/readme/self-host-installer.webp")
                  .attr(
                    "alt",
                    "The GAIA installer: Node.js, the GAIA CLI and Docker installed, then GAIA downloading with a progress bar and a row per service",
                  )
                  .attr("width", "2400")
                  .attr("height", "1350")
                  .attr("sizes", "(min-width: 896px) 896px, 100vw")
                  .attr("fetchpriority", "high")
                  .class("h-full w-full rounded-4xl object-cover"),
              ),
          ),
        h.section
          .class(HERO_SECTION)
          .children(
            h.h1
              .class(HERO_TITLE)
              .children("Your own GAIA, on your own machine"),
            h.p
              .class(HERO_COPY)
              .children(
                "One command sets it up. Your data stays in Docker volumes on your machine, and your AI keys stay yours.",
              ),
          ),
        h.section
          .class(STEPS_SECTION)
          .children(
            SectionHeader(h),
            NumberedSteps(h, model, h.props),
          ),
        h.section
          .class(STEPS_SECTION)
          .children(
            h.h2
              .class(QUESTIONS_TITLE)
              .children("Questions, answered"),
            FaqAccordion(h, h.props),
          ),
        h.div
          .class(ACTIONS)
          .children(
            h.a
              .attr("href", h.props.selfHostDocsUrl)
              .attr("target", "_blank")
              .attr("rel", "noopener noreferrer")
              .class(BUTTON_PRIMARY)
              .children("Read the self-hosting guide"),
            h.a
              .attr("href", h.props.repoUrl)
              .attr("target", "_blank")
              .attr("rel", "noopener noreferrer")
              .class(BUTTON_BORDERED)
              .children("View on GitHub"),
            h.a
              .attr("href", "/open-source-ai-assistant")
              .class(BUTTON_LIGHT)
              .children("Why self-host GAIA"),
          ),
      ),
});

/** Nothing to provide: the page reads its copy and commands from props. */
export const CliPage = CliPageNoDeps;
