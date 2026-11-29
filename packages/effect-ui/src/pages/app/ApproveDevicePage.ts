import { UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Schema } from "effect";
import type { FeatureGlyphPath } from "../marketing/featuresIcons";
import {
  BUTTON_BASE,
  BUTTON_MD,
  BUTTON_SOLID_PRIMARY,
  SettingsChip,
} from "../settings/SettingsControls";
import { UTILITY_GLYPHS } from "./utilityIcons";

/**
 * `/settings/devices/approve`, ported 1:1 from
 * `apps/web/src/app/[locale]/(main)/settings/devices/approve/page.tsx`,
 * `features/devices/components/ApproveDeviceForm.tsx`, `DeviceSetupGuide.tsx`,
 * `PairingCodeInput.tsx`, `components/ui/CopyButton.tsx` and the shared
 * `input-otp` slots.
 *
 * The route reads `?effect=1` and `?code=`; the code prefills the OTP and, as
 * in React, suppresses the setup guide for a visitor who came from the CLI.
 * Typing fills the controlled slots. The approve call, its success toast and
 * the four-second redirect to `/settings/devices` are React-only and not
 * wired here; the paired screen is painted from a message so its resting tree
 * stays testable.
 */

// ---------------------------------------------------------------------------
// Props and model
// ---------------------------------------------------------------------------

const PAIRING_CODE_LENGTH = 8;
const PAIRING_CODE_GROUP_LENGTH = PAIRING_CODE_LENGTH / 2;

const FIRST_GROUP = Array.from(
  { length: PAIRING_CODE_GROUP_LENGTH },
  (_, index) => index,
);
const SECOND_GROUP = Array.from(
  { length: PAIRING_CODE_GROUP_LENGTH },
  (_, index) => index + PAIRING_CODE_GROUP_LENGTH,
);

const ApproveDeviceProps = Schema.Struct({
  /** `searchParams.get("code") ?? ""`, already decoded by the route. */
  prefilledCode: Schema.String,
});

export type ApproveDeviceProps = typeof ApproveDeviceProps.Type;

const ApproveDeviceModel = Schema.Struct({
  code: Schema.String,
  approvedName: Schema.NullOr(Schema.String),
});

export type ApproveDeviceModel = typeof ApproveDeviceModel.Type;

export const ApproveDeviceMessage = UiSchema.TaggedEnum({
  UpdatedCode: { value: Schema.String },
  Approved: { name: Schema.String },
  NothingChanged: {},
});

type ApproveH = H<typeof ApproveDeviceMessage.Type>;

/** The route's `normalizePairingCode`; uppercase, alphanumerics only, 8 max. */
const normalizePairingCode = (raw: string): string =>
  raw
    .toUpperCase()
    .replace(/[^A-Z0-9]/g, "")
    .slice(0, PAIRING_CODE_LENGTH);

// ---------------------------------------------------------------------------
// Classes
// ---------------------------------------------------------------------------

const PAGE = "mx-auto flex w-full max-w-lg flex-col px-6 py-16";
const CARD = "flex flex-col rounded-2xl bg-zinc-800 p-6";
const CARD_HEADER = "flex gap-3.5 pb-5";
const ICON_TILE =
  "flex size-10 shrink-0 items-center justify-center rounded-xl bg-zinc-900";
const HEADER_BODY = "flex flex-col gap-1 pt-0.5";
const HEADER_ROW = "flex items-center gap-2";
const HEADER_TITLE = "text-lg font-medium leading-none";
const HEADER_COPY = "text-pretty text-sm text-zinc-400";
const DIVIDER =
  "shrink-0 bg-divider border-none w-full h-divider bg-zinc-700/50";
const GUIDE_WRAP = "py-5";
const GUIDE_LIST = "flex flex-col gap-5";
const GUIDE_ITEM = "flex gap-3";
const GUIDE_NUMBER =
  "mt-px flex size-5 shrink-0 items-center justify-center rounded-full bg-zinc-900 text-[11px] font-medium text-zinc-400 tabular-nums";
const GUIDE_BODY = "flex min-w-0 flex-1 flex-col gap-2";
const GUIDE_TEXT = "flex flex-col gap-0.5";
const GUIDE_TITLE = "text-sm font-medium text-zinc-100";
const GUIDE_COPY = "text-pretty text-sm text-zinc-400";
const COMMAND_ROW =
  "flex items-center gap-2 rounded-xl bg-zinc-900 py-1 pr-1 pl-3";
const COMMAND = "min-w-0 flex-1 truncate font-mono text-xs text-zinc-300";
const COPY_BUTTON =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none outline-solid outline-transparent select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none hover:opacity-hover px-0 !gap-0 min-w-10 w-10 h-10 text-small rounded-medium bg-transparent text-default-foreground shrink-0 text-zinc-400 data-[hover=true]:text-zinc-100";

const INPUT_BLOCK = "flex flex-col gap-3 pt-5";
const INPUT_LABEL = "text-sm font-medium text-zinc-100";
const OTP_CONTAINER = "flex items-center gap-1.5 has-disabled:opacity-50";
const OTP_GROUP = "flex items-center gap-1.5";
const OTP_SLOT =
  "relative flex size-11 items-center justify-center text-base font-medium text-zinc-100 font-mono bg-zinc-900 rounded-xl border-0 first:rounded-xl first:border-l-0 last:rounded-xl shadow-none transition-[background-color,box-shadow] outline-none data-[active=true]:bg-zinc-800 data-[active=true]:ring-2 data-[active=true]:ring-primary/70 data-[active=true]:z-10";
const OTP_INPUT =
  "position:absolute;inset:0;width:100%;height:100%;display:flex;text-align:left;opacity:1;color:transparent;pointer-events:all;background:transparent;caret-color:transparent;border:0 solid transparent;outline:0 solid transparent;box-shadow:none;line-height:1;letter-spacing:-.5em;font-size:var(--root-height);font-family:monospace;font-variant-numeric:tabular-nums";
const CARET_WRAP =
  "pointer-events-none absolute inset-0 flex items-center justify-center";
const CARET = "animate-caret-blink h-4 w-px bg-foreground";
const SEPARATOR = "size-3 text-zinc-600";

const APPROVE_BUTTON = `${BUTTON_BASE} ${BUTTON_MD} ${BUTTON_SOLID_PRIMARY}`;
const BUTTON_DISABLED = "opacity-disabled pointer-events-none";

const SUCCESS_CARD =
  "flex flex-col items-center gap-4 rounded-2xl bg-zinc-800 p-8 text-center";
const SUCCESS_BODY = "flex flex-col gap-1";
const SUCCESS_TITLE = "text-lg font-medium";
const SUCCESS_COPY = "text-pretty text-sm text-zinc-400";

const BRIDGE_CLI_NAME = "gaia";
const BRIDGE_ADD_COMMAND = "gaia bridge add";
const BRIDGE_UP_COMMAND = "gaia bridge up";
const NPM_INSTALL_COMMAND = "npm install -g @heygaia/cli";

// ---------------------------------------------------------------------------
// Icons
// ---------------------------------------------------------------------------

const glyph = <M>(h: H<M>, name: string, size: number, className?: string) => {
  const paths: readonly FeatureGlyphPath[] = UTILITY_GLYPHS[name] ?? [];
  const base = h.svg
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("width", String(size))
    .attr("height", String(size))
    .attr("viewBox", "0 0 24 24")
    .attr("fill", "currentColor")
    .attr("stroke", "none")
    .attr("stroke-width", "0")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round");
  const svg = className === undefined ? base : base.class(className);

  return svg.children(
    paths.map((path, index) => {
      const element = h.path
        .key(String(index))
        .attr("d", path.d)
        .attr("fill", "currentColor");
      return path.fillRule === undefined
        ? element
        : element.attr("fill-rule", path.fillRule);
    }),
  );
};

/** `CopyButton`'s resting icon button. */
const CopyButton = <M>(h: H<M>) =>
  h.button
    .attr("type", "button")
    .attr("data-react-aria-pressable", "true")
    .attr("aria-label", "Copy to clipboard")
    .class(COPY_BUTTON)
    .children(glyph(h, "Copy01Icon", 24, "h-4 w-4"));

const CommandRow = <M>(h: H<M>, command: string) =>
  h.div
    .class(COMMAND_ROW)
    .children(h.code.class(COMMAND).children(command), CopyButton(h));

const SetupGuide = <M>(h: H<M>) =>
  h.ol.class(GUIDE_LIST).children(
    [
      {
        title: `Install the ${BRIDGE_CLI_NAME} CLI`,
        description: "On the machine you want to connect to GAIA.",
        command: NPM_INSTALL_COMMAND,
      },
      {
        title: "Start the guided setup",
        description:
          "It pairs this machine with your account, then walks you through exposing a local MCP server or folder.",
        command: BRIDGE_ADD_COMMAND,
      },
      {
        title: "Enter the pairing code",
        description:
          "The CLI prints a short code and waits. Type it below to approve this machine.",
      },
    ].map((step, index) =>
      h.li
        .key(step.title)
        .class(GUIDE_ITEM)
        .children(
          h.span.class(GUIDE_NUMBER).children(String(index + 1)),
          h.div
            .class(GUIDE_BODY)
            .children(
              h.div
                .class(GUIDE_TEXT)
                .children(
                  h.p.class(GUIDE_TITLE).children(step.title),
                  h.p.class(GUIDE_COPY).children(step.description),
                ),
              step.command === undefined
                ? undefined
                : CommandRow(h, step.command),
            ),
        ),
    ),
  );

// ---------------------------------------------------------------------------
// OTP
// ---------------------------------------------------------------------------

const Slot = (
  h: ApproveH,
  index: number,
  char: string | undefined,
  active: boolean,
) =>
  h.div
    .attr("data-slot", "input-otp-slot")
    .attr("data-active", active ? "true" : "false")
    .key(String(index))
    .class(OTP_SLOT)
    .children(
      char ?? undefined,
      active && char === undefined
        ? h.div.class(CARET_WRAP).children(h.div.class(CARET))
        : undefined,
    );

const PairingCodeInput = (
  h: ApproveH,
  code: string,
  press: (value: string) => typeof ApproveDeviceMessage.Type,
) => {
  const activeIndex = Math.min(code.length, PAIRING_CODE_LENGTH - 1);
  const slots = Array.from({ length: PAIRING_CODE_LENGTH }, (_, index) =>
    Slot(h, index, code[index], index === activeIndex),
  );

  return h.div
    .attr("data-input-otp-container", "true")
    .class(OTP_CONTAINER)
    .style({
      position: "relative",
      cursor: "text",
      userSelect: "none",
      webkitUserSelect: "none",
      pointerEvents: "none",
    })
    .children(
      h.div
        .attr("data-slot", "input-otp-group")
        .class(OTP_GROUP)
        .children(FIRST_GROUP.map((index) => slots[index])),
      h.div
        .attr("data-slot", "input-otp-separator")
        .attr("aria-hidden", "true")
        .children(glyph(h, "MinusSignIcon", 24, SEPARATOR)),
      h.div
        .attr("data-slot", "input-otp-group")
        .class(OTP_GROUP)
        .children(SECOND_GROUP.map((index) => slots[index])),
      h.div
        .style({ position: "absolute", inset: "0", pointerEvents: "none" })
        .children(
          h.input
            .attr("data-input-otp", "true")
            .attr(
              "data-input-otp-placeholder-shown",
              code.length === 0 ? "true" : undefined,
            )
            .attr("autofocus", "")
            .attr("autocomplete", "off")
            .attr("inputmode", "numeric")
            .attr("pattern", "^[A-HJ-NP-Za-hj-np-z2-9]*$")
            .attr("aria-label", "Pairing code")
            .attr("id", "pairing-code")
            .attr("maxlength", String(PAIRING_CODE_LENGTH))
            .attr("value", code)
            .attr("style", OTP_INPUT)
            .on("input", ({ value }) => press(normalizePairingCode(value))),
        ),
    );
};

// ---------------------------------------------------------------------------
// Pieces
// ---------------------------------------------------------------------------

const ApprovedCard = <M>(h: H<M>, name: string) =>
  h.div
    .class(SUCCESS_CARD)
    .children(
      glyph(h, "CheckmarkCircle02Icon", 24, "size-10 text-success"),
      h.div
        .class(SUCCESS_BODY)
        .children(
          h.h2.class(SUCCESS_TITLE).children("Device paired"),
          h.p
            .class(SUCCESS_COPY)
            .children(
              `\u201c${name}\u201d is now linked. Head back to your terminal to finish choosing what it exposes, then run `,
              h.span.class("font-mono").children(BRIDGE_UP_COMMAND),
              " to connect.",
            ),
        ),
      h.button
        .attr("type", "button")
        .attr("data-react-aria-pressable", "true")
        .class(APPROVE_BUTTON)
        .children("Manage devices"),
    );

const ApproveForm = (
  h: ApproveH,
  model: ApproveDeviceModel,
  cameFromCli: boolean,
  press: (value: string) => typeof ApproveDeviceMessage.Type,
) => {
  const disabled = model.code.length < PAIRING_CODE_LENGTH;

  return h.div.class(CARD).children(
    h.header
      .class(CARD_HEADER)
      .children(
        h.div
          .class(ICON_TILE)
          .children(glyph(h, "ComputerIcon", 24, "size-5 text-zinc-300")),
        h.div
          .class(HEADER_BODY)
          .children(
            h.div
              .class(HEADER_ROW)
              .children(
                h.h2.class(HEADER_TITLE).children("Add a device"),
                SettingsChip(h, "Beta", "success"),
              ),
            h.p
              .class(HEADER_COPY)
              .children(
                cameFromCli
                  ? "Confirm the code from your terminal to link this machine to your account."
                  : "Connect a machine so GAIA can reach its local MCP servers and files.",
              ),
          ),
      ),
    h.div
      .attr("data-slot", "divider")
      .attr("role", "separator")
      .attr("data-orientation", "horizontal")
      .class(DIVIDER),
    cameFromCli ? undefined : h.div.class(GUIDE_WRAP).children(SetupGuide(h)),
    cameFromCli
      ? undefined
      : h.div
          .attr("data-slot", "divider")
          .attr("role", "separator")
          .attr("data-orientation", "horizontal")
          .class(DIVIDER),
    h.div.class(INPUT_BLOCK).children(
      h.label
        .attr("for", "pairing-code")
        .class(INPUT_LABEL)
        .children("Pairing code"),
      PairingCodeInput(h, model.code, press),
      h.button
        .attr("type", "button")
        .attr("data-react-aria-pressable", "true")
        .attr("disabled", disabled ? "true" : undefined)
        .class(`${APPROVE_BUTTON} ${disabled ? BUTTON_DISABLED : ""}`.trim())
        .children("Approve device"),
    ),
  );
};

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const ApproveDevicePageDef = Html.component({
  name: "ApproveDevicePage",
  props: ApproveDeviceProps,
  model: ApproveDeviceModel,
  message: ApproveDeviceMessage,
});

export const ApproveDevicePageNoDeps = ApproveDevicePageDef.make({
  init: ($) => ({
    code: normalizePairingCode($.props.prefilledCode),
    approvedName: null,
  }),

  update: {
    UpdatedCode: ($, { value }) =>
      $.evolve({ code: normalizePairingCode(value) }),
    Approved: ($, { name }) => $.evolve({ approvedName: name }),
    NothingChanged: ($) => $.model,
  },

  view: (h, model) => {
    const cameFromCli = h.props.prefilledCode !== "";
    const press = (value: string) =>
      ApproveDeviceMessage.UpdatedCode({ value });

    return h.div
      .class(PAGE)
      .children(
        model.approvedName === null
          ? ApproveForm(h, model, cameFromCli, press)
          : ApprovedCard(h, model.approvedName),
      );
  },
});

export const ApproveDevicePage = ApproveDevicePageNoDeps;
