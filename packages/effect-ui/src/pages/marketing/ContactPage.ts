import { Command, Component, Mount, UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Effect, Schema } from "effect";
import { AsyncResult } from "effect/reactivity";
import { Api, type ApiError } from "../../services/Api";
import { envelopeMessage } from "./apiErrorMessage";
import {
  CONTACT_EMAIL_LINKS,
  CONTACT_FORM_MESSAGES,
  CONTACT_SOCIAL_LINKS,
  FORM_VALIDATION,
  isSupportRequestType,
  SUPPORT_REQUEST_TYPE_LABELS,
  SUPPORT_REQUEST_TYPES,
  TOAST_MESSAGES,
  validateEmail,
} from "./contactContent";
import { contactIcon } from "./contactIcons";
import {
  GetMarketingCurrentUser,
  type MarketingCurrentUser,
} from "./currentUser";
import { renderTurnstile, resetTurnstile, turnstileToken } from "./turnstile";

/**
 * `/contact`, ported 1:1 from
 * `apps/web/src/app/[locale]/(landing)/contact/page.tsx`,
 * `apps/web/src/features/contact/components/ContactForm.tsx`,
 * `ContactSidebar.tsx` and `useVisitorContact.ts`.
 *
 * The React page asks two questions at render time — whether the deployment
 * has GAIA support (`useDeployment().gaia_support`) and whether the sender has
 * a session email (`useCurrentUser().email`) — and paints one of four trees.
 * A marketing visitor with no session on hosted GAIA sees the visitor form;
 * a signed-in sender sees the same form without Email, Name or Turnstile, and
 * submits through the session route. Both are ported, branching on
 * `GET /user/me`. The self-hosted notice is not ported; the route report lists
 * it.
 *
 * Every class is the one `@heroui/theme` resolves for the same props, taken
 * from the React components' rendered output. The substitutions, all on
 * controls HeroUI drives from JavaScript:
 *
 * - The Request Type `Select`'s trigger is a plain `div` with HeroUI's own
 *   trigger classes, with a transparent native `<select>` laid over it.
 *   HeroUI's popover is React-only surface; the browser's picker replaces it.
 * - The email `validate` error is shown once the field is edited or blurred,
 *   as React Aria shows it after a commit. Only the visitor form has the field.
 * - React's `toast` calls are an inline notice in the same slot, so the
 *   submission's validation, success and failure are visible in the preview.
 *
 * The visitor form mounts Cloudflare Turnstile when a site key is configured:
 * the widget renders into the `#cf-turnstile` box React gives the React
 * component, and the token is read at submit time and reset after every
 * attempt, as `useVisitorContact` does. Without a key the page paints React's
 * own fallback: the "not configured" alert and a disabled submit.
 */

// ---------------------------------------------------------------------------
// HeroUI classes
// ---------------------------------------------------------------------------

const PAGE =
  "flex min-h-screen w-full flex-col items-center justify-center bg-linear-to-b from-zinc-900 to-black px-4 py-16 sm:px-6 lg:px-8";
const HEADER = "text-center";
const HEADING =
  "font-serif text-4xl sm:text-6xl lg:text-8xl font-light tracking-tight text-balance";
const SUBTITLE = "mt-3 text-foreground-500";
const CONTENT = "mt-16 grid w-full max-w-5xl gap-10 md:grid-cols-[250px_1fr]";
const SIDEBAR = "border-zinc-800 md:border-r md:pr-10";
const INQUIRIES_HEADING = "mb-4 text-lg font-medium";
const FORM = "grid gap-6";
const SIDEBAR_HEADING = "text-base font-semibold tracking-tight";
const SIDEBAR_LINK =
  "text-muted-foreground inline-flex items-center gap-2 text-foreground-500 hover:underline";
const SOCIAL_LINK = "hover:text-foreground";

const FIELD_BASE = "group flex flex-col data-[hidden=true]:hidden w-full";
const INPUT_WRAPPER =
  "relative w-full inline-flex tap-highlight-transparent shadow-xs px-3 bg-default-100 data-[hover=true]:bg-default-200 group-data-[focus=true]:bg-default-100 min-h-10 rounded-medium flex-col items-start justify-center gap-0 transition-background motion-reduce:transition-none !duration-150 outline-solid outline-transparent group-data-[focus-visible=true]:z-10 group-data-[focus-visible=true]:ring-2 group-data-[focus-visible=true]:ring-focus group-data-[focus-visible=true]:ring-offset-2 group-data-[focus-visible=true]:ring-offset-background h-14 py-2";
const INPUT_WRAPPER_INVALID =
  "!bg-danger-50 data-[hover=true]:!bg-danger-100 group-data-[focus=true]:!bg-danger-50";
const INPUT_LABEL =
  "absolute z-10 pointer-events-none origin-top-left shrink-0 rtl:origin-top-right subpixel-antialiased block text-foreground-500 cursor-text will-change-auto !duration-200 !ease-out motion-reduce:transition-none transition-[transform,color,left,opacity,translate,scale] group-data-[filled-within=true]:text-default-600 group-data-[filled-within=true]:pointer-events-auto group-data-[filled-within=true]:scale-85 text-small group-data-[filled-within=true]:-translate-y-[calc(50%_+_var(--heroui-font-size-small)/2_-_6px)] pe-2 max-w-full text-ellipsis overflow-hidden";
const REQUIRED_MARK = "after:content-['*'] after:text-danger after:ms-0.5";
const INVALID_LABEL = "!text-danger";
const INNER_WRAPPER =
  "inline-flex w-full items-center h-full box-border group-data-[has-label=true]:items-end pb-0.5";
const INPUT_CONTROL =
  "w-full font-normal bg-transparent !outline-solid placeholder:text-foreground-500 focus-visible:outline-solid outline-transparent data-[has-start-content=true]:ps-1.5 data-[has-end-content=true]:pe-1.5 data-[type=color]:rounded-none file:cursor-pointer file:bg-transparent file:border-0 autofill:bg-transparent bg-clip-text dark:autofill:[-webkit-text-fill-color:hsl(var(--heroui-foreground))] [&::-ms-reveal]:hidden text-small group-data-[has-value=true]:text-default-foreground";
const INVALID_CONTROL = "!placeholder:text-danger !text-danger";
const HELPER_WRAPPER =
  "hidden group-data-[has-helper=true]:flex p-1 relative flex-col gap-1.5";
const ERROR_MESSAGE = "text-tiny text-danger";

const TEXTAREA_WRAPPER =
  "relative w-full inline-flex tap-highlight-transparent shadow-xs px-3 bg-default-100 data-[hover=true]:bg-default-200 group-data-[focus=true]:bg-default-100 min-h-10 rounded-medium flex-col items-start justify-center gap-0 !h-auto transition-background motion-reduce:transition-none !duration-150 outline-solid outline-transparent group-data-[focus-visible=true]:z-10 group-data-[focus-visible=true]:ring-2 group-data-[focus-visible=true]:ring-focus group-data-[focus-visible=true]:ring-offset-2 group-data-[focus-visible=true]:ring-offset-background h-14 py-2";
const TEXTAREA_LABEL =
  "z-10 pointer-events-none origin-top-left shrink-0 rtl:origin-top-right subpixel-antialiased block text-foreground-500 cursor-text relative will-change-auto !duration-200 !ease-out motion-reduce:transition-none transition-[transform,color,left,opacity,translate,scale] group-data-[filled-within=true]:text-default-600 group-data-[filled-within=true]:pointer-events-auto group-data-[filled-within=true]:scale-85 text-small pb-0.5 pe-2 max-w-full text-ellipsis overflow-hidden";
const TEXTAREA_INNER =
  "inline-flex w-full h-full box-border items-start group-data-[has-label=true]:items-start pb-0.5";
const TEXTAREA_CONTROL =
  "w-full font-normal bg-transparent !outline-solid placeholder:text-foreground-500 focus-visible:outline-solid outline-transparent data-[has-start-content=true]:ps-1.5 data-[has-end-content=true]:pe-1.5 data-[type=color]:rounded-none file:cursor-pointer file:bg-transparent file:border-0 autofill:bg-transparent bg-clip-text dark:autofill:[-webkit-text-fill-color:hsl(var(--heroui-foreground))] [&::-ms-reveal]:hidden text-small resize-none data-[hide-scroll=true]:scrollbar-hide group-data-[has-value=true]:text-default-foreground pt-0 transition-height !duration-100 motion-reduce:transition-none pe-0";

const SELECT_BASE =
  "group inline-flex flex-col relative w-full transition-background motion-reduce:transition-none !duration-150";
const SELECT_TRIGGER =
  "relative px-3 w-full inline-flex shadow-xs tap-highlight-transparent group-data-[focus=true]:bg-default-200 rounded-medium flex-col items-start justify-center gap-0 bg-default-100 data-[hover=true]:bg-default-200 outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 h-14 min-h-14 py-2";
const SELECT_LABEL =
  "block absolute z-10 flex-shrink-0 subpixel-antialiased text-foreground-500 pointer-events-none group-data-[has-label-outside=true]:pointer-events-auto cursor-pointer will-change-auto origin-top-left rtl:origin-top-right !duration-200 !ease-out transition-[transform,color,left,opacity,translate,scale] motion-reduce:transition-none group-data-[filled=true]:text-default-600 group-data-[filled=true]:scale-85 text-small group-data-[filled=true]:-translate-y-[calc(50%_+_var(--heroui-font-size-small)/2_-_6px)] pe-2 max-w-full text-ellipsis overflow-hidden";
const SELECT_INNER =
  "inline-flex h-fit w-[calc(100%_-theme(spacing.6))] min-h-4 items-center gap-1.5 box-border group-data-[has-label=true]:pt-4";
const SELECT_VALUE =
  "text-foreground-500 font-normal w-full text-start text-small truncate group-data-[has-value=true]:text-default-foreground";
const SELECT_ICON = "absolute end-3 w-4 h-4";

const NATIVE_SELECT =
  "absolute inset-0 z-10 h-full w-full cursor-pointer appearance-none border-0 bg-transparent p-0 opacity-0 outline-none";

const BUTTON =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 px-4 min-w-20 h-10 text-small gap-2 rounded-medium [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none bg-primary text-primary-foreground data-[hover=true]:opacity-hover";

const ALERT = "text-sm text-danger";
const SUCCESS = "text-sm text-success";
const SUBMIT_ROW = "flex justify-end";

// ---------------------------------------------------------------------------
// Model and messages
// ---------------------------------------------------------------------------

/**
 * `useVisitorContact()`'s reply fields plus the sender's edits, and what the
 * form shows after an attempt. `noticeKind` is the toast the React hook would
 * have raised: a validation or API failure, or a submitted request.
 */
export const ContactModel = Schema.Struct({
  email: Schema.String,
  name: Schema.String,
  type: Schema.String,
  title: Schema.String,
  description: Schema.String,
  emailTouched: Schema.Boolean,
  submitting: Schema.Boolean,
  notice: Schema.String,
  noticeKind: Schema.Literals(["none", "error", "success"]),
});

export type ContactModel = typeof ContactModel.Type;

export const ContactMessage = UiSchema.TaggedEnum({
  UpdatedEmail: { value: Schema.String },
  UpdatedName: { value: Schema.String },
  UpdatedType: { value: Schema.String },
  UpdatedTitle: { value: Schema.String },
  UpdatedDescription: { value: Schema.String },
  BlurredEmail: {},
  PressedSubmit: {},
  SucceededRequest: { message: Schema.String },
  FailedRequest: { message: Schema.String },
});

type ContactH = H<typeof ContactMessage.Type>;

const ContactProps = Schema.Struct({
  /** `NEXT_PUBLIC_TURNSTILE_SITE_KEY`; empty means the form cannot be sent. */
  turnstileSiteKey: Schema.String,
  /** The route's `?type=` preset, already validated against the request types. */
  initialType: Schema.String,
  initialTitle: Schema.String,
  initialDescription: Schema.String,
});

export type ContactProps = typeof ContactProps.Type;

// ---------------------------------------------------------------------------
// Submit
// ---------------------------------------------------------------------------

/** `SupportRequestSubmissionResponse`, the fields the form reads. */
const SubmissionResponse = Schema.Struct({
  success: Schema.Boolean,
  message: Schema.String,
  ticket_id: Schema.optionalKey(Schema.NullOr(Schema.String)),
});

const submitted = (response: {
  readonly success: boolean;
  readonly message: string;
  readonly ticket_id?: string | null;
}) => {
  if (!response.success) {
    return ContactMessage.FailedRequest({
      message: response.message || TOAST_MESSAGES.GENERIC_ERROR,
    });
  }
  return ContactMessage.SucceededRequest({
    message:
      response.ticket_id === undefined || response.ticket_id === null
        ? TOAST_MESSAGES.SUCCESS
        : `${TOAST_MESSAGES.SUCCESS} Ticket ID: ${response.ticket_id}`,
  });
};

/**
 * `useVisitorContact().verify` then `supportApi.submitPublicRequest`: the
 * visitor route, behind Turnstile. The token is minted here rather than in the
 * Model because it is single-use state the widget owns; a widget that never
 * produces one earns React's own "could not verify" message, and no request is
 * sent without it. The widget is reset once the attempt settles, so the next
 * submit carries a fresh token.
 */
export class SubmitContactRequest extends Command.Service<SubmitContactRequest>()(
  "Marketing/SubmitContactRequest",
  {
    args: {
      type: Schema.Literals([
        SUPPORT_REQUEST_TYPES.SUPPORT,
        SUPPORT_REQUEST_TYPES.FEATURE,
      ]),
      title: Schema.String,
      description: Schema.String,
      email: Schema.String,
      name: Schema.String,
    },
    success: ContactMessage,
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return ({ type, title, description, email, name }) =>
        Effect.gen(function* () {
          const token = yield* Effect.tryPromise({
            try: () => turnstileToken(),
            catch: (cause) => cause,
          }).pipe(
            Effect.match({
              onSuccess: (value) => ({ verified: true as const, value }),
              onFailure: () => ({ verified: false as const }),
            }),
          );

          if (!token.verified) {
            return ContactMessage.FailedRequest({
              message: CONTACT_FORM_MESSAGES.VERIFICATION_FAILED,
            });
          }

          return yield* api
            .request(
              "/support/requests/public",
              {
                method: "POST",
                body: JSON.stringify({
                  type,
                  title,
                  description,
                  email,
                  name: name === "" ? null : name,
                  turnstile_token: token.value,
                }),
              },
              SubmissionResponse,
            )
            .pipe(
              Effect.match({
                onSuccess: submitted,
                onFailure: (error) =>
                  ContactMessage.FailedRequest({
                    message: envelopeMessage(
                      error,
                      TOAST_MESSAGES.GENERIC_ERROR,
                    ),
                  }),
              }),
              Effect.ensuring(Effect.sync(resetTurnstile)),
            );
        });
    }),
  );
}

/**
 * `supportApi.submitRequest`: the session route. No email, name or Turnstile
 * travel with it, and a transport failure shows the hook's generic message
 * (only the visitor route surfaces the server's words).
 */
export class SubmitSignedInContactRequest extends Command.Service<SubmitSignedInContactRequest>()(
  "Marketing/SubmitSignedInContactRequest",
  {
    args: {
      type: Schema.Literals([
        SUPPORT_REQUEST_TYPES.SUPPORT,
        SUPPORT_REQUEST_TYPES.FEATURE,
      ]),
      title: Schema.String,
      description: Schema.String,
    },
    success: ContactMessage,
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return ({ type, title, description }) =>
        api
          .request(
            "/support/requests",
            {
              method: "POST",
              body: JSON.stringify({ type, title, description }),
            },
            SubmissionResponse,
          )
          .pipe(
            Effect.match({
              onSuccess: submitted,
              onFailure: () =>
                ContactMessage.FailedRequest({
                  message: TOAST_MESSAGES.GENERIC_ERROR,
                }),
            }),
          );
    }),
  );
}

type UserResult = AsyncResult.AsyncResult<MarketingCurrentUser, ApiError>;

/** `useCurrentUser().email`: a failed session read is a visitor. */
const currentUserOf = (result: UserResult): MarketingCurrentUser | undefined =>
  AsyncResult.match(result, {
    onInitial: () => undefined,
    onFailure: () => undefined,
    onSuccess: ({ value }) => value,
  });

const isSignedIn = (user: MarketingCurrentUser | undefined): boolean =>
  user !== undefined &&
  user.email !== null &&
  user.email !== undefined &&
  user.email !== "";

// ---------------------------------------------------------------------------
// Fields
// ---------------------------------------------------------------------------

interface FieldOptions {
  readonly id: string;
  readonly label: string;
  readonly placeholder: string;
  readonly value: string;
  readonly type?: "text" | "email";
  readonly autoComplete?: string;
  readonly maxLength?: number;
  readonly required?: boolean;
  /** HeroUI's `errorMessage`; the same message the React field paints. */
  readonly error?: string | null;
  readonly onInput: (value: string) => typeof ContactMessage.Type;
  readonly onBlur?: () => typeof ContactMessage.Type;
}

const field = (h: ContactH, options: FieldOptions) => {
  const filled = options.value !== "";
  const invalid = options.error !== undefined && options.error !== null;
  const errorId = `${options.id}-error`;

  return h.div
    .attr("data-slot", "base")
    .attr("data-filled", "true")
    .attr("data-filled-within", "true")
    .attr("data-required", options.required === true ? "true" : undefined)
    .attr("data-invalid", invalid ? "true" : undefined)
    .attr("data-has-elements", "true")
    .attr("data-has-helper", invalid ? "true" : undefined)
    .attr("data-has-label", "true")
    .attr("data-has-value", "true")
    .class(filled ? `${FIELD_BASE} is-filled` : FIELD_BASE)
    .children(
      h.div
        .attr("data-slot", "input-wrapper")
        .class(
          invalid ? `${INPUT_WRAPPER} ${INPUT_WRAPPER_INVALID}` : INPUT_WRAPPER,
        )
        .style({ cursor: "text" })
        .children(
          h.label
            .attr("data-slot", "label")
            .attr("id", `${options.id}-label`)
            .attr("for", options.id)
            .class(
              [
                INPUT_LABEL,
                options.required === true ? REQUIRED_MARK : undefined,
                invalid ? INVALID_LABEL : undefined,
              ]
                .filter((part) => part !== undefined)
                .join(" "),
            )
            .children(options.label),
          h.div
            .attr("data-slot", "inner-wrapper")
            .class(INNER_WRAPPER)
            .children(
              h.input
                .attr("data-slot", "input")
                .attr("data-filled", filled ? "true" : undefined)
                .attr("data-filled-within", filled ? "true" : undefined)
                .attr("id", options.id)
                .attr("type", options.type ?? "text")
                .attr("autocomplete", options.autoComplete)
                .attr("maxlength", options.maxLength?.toString())
                .attr("required", options.required === true ? "" : undefined)
                .attr("tabindex", "0")
                .attr("aria-labelledby", `${options.id}-label`)
                .attr("aria-describedby", invalid ? errorId : undefined)
                .attr("aria-invalid", invalid ? "true" : undefined)
                .attr("placeholder", options.placeholder)
                .class(
                  [
                    INPUT_CONTROL,
                    invalid ? INVALID_CONTROL : undefined,
                    filled ? "is-filled" : undefined,
                  ]
                    .filter((part) => part !== undefined)
                    .join(" "),
                )
                .value(options.value)
                .on("input", ({ value }) => options.onInput(value))
                .on("blur", () =>
                  options.onBlur === undefined ? undefined : options.onBlur(),
                ),
            ),
        ),
      h.div
        .attr("data-slot", "helper-wrapper")
        .class(HELPER_WRAPPER)
        .children(
          h.div
            .attr("id", errorId)
            .attr("data-slot", "error-message")
            .class(ERROR_MESSAGE)
            .children(options.error ?? ""),
        ),
    );
};

const descriptionField = (h: ContactH, value: string) =>
  h.div
    .attr("data-slot", "base")
    .attr("data-filled", "true")
    .attr("data-filled-within", "true")
    .attr("data-required", "true")
    .attr("data-has-elements", "true")
    .attr("data-has-label", "true")
    .attr("data-has-value", "true")
    .class(value === "" ? FIELD_BASE : `${FIELD_BASE} is-filled`)
    .children(
      h.div
        .attr("data-slot", "input-wrapper")
        .attr("data-has-multiple-rows", "true")
        .class(TEXTAREA_WRAPPER)
        .style({ cursor: "text" })
        .children(
          h.label
            .attr("data-slot", "label")
            .attr("id", "contact-description-label")
            .attr("for", "contact-description")
            .class(`${TEXTAREA_LABEL} ${REQUIRED_MARK}`)
            .children("Description"),
          h.div
            .attr("data-slot", "inner-wrapper")
            .class(TEXTAREA_INNER)
            .children(
              h.textarea
                .attr("data-slot", "input")
                .attr("data-filled", value === "" ? undefined : "true")
                .attr("data-filled-within", value === "" ? undefined : "true")
                .attr("id", "contact-description")
                .attr("required", "")
                .attr(
                  "maxlength",
                  String(FORM_VALIDATION.MAX_DESCRIPTION_LENGTH),
                )
                .attr("rows", "4")
                .attr("tabindex", "0")
                .attr("aria-labelledby", "contact-description-label")
                .attr("data-hide-scroll", "true")
                .attr(
                  "placeholder",
                  "Please provide detailed information about your request...",
                )
                .class(
                  value === ""
                    ? TEXTAREA_CONTROL
                    : `${TEXTAREA_CONTROL} is-filled`,
                )
                .value(value)
                .on("input", ({ value: next }) =>
                  ContactMessage.UpdatedDescription({ value: next }),
                ),
            ),
        ),
    );

const chevron = (h: ContactH) =>
  h.svg
    .attr("aria-hidden", "true")
    .attr("fill", "none")
    .attr("height", "1em")
    .attr("role", "presentation")
    .attr("stroke", "currentColor")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round")
    .attr("stroke-width", "1.5")
    .attr("viewBox", "0 0 24 24")
    .attr("width", "1em")
    .attr("data-slot", "selectorIcon")
    .attr("data-open", "false")
    .class(SELECT_ICON)
    .children(h.path.attr("d", "m6 9 6 6 6-6"));

const requestTypeSelect = (h: ContactH, value: string) => {
  const selected = isSupportRequestType(value) ? value : "";
  const shown =
    selected === ""
      ? "Select a request type"
      : SUPPORT_REQUEST_TYPE_LABELS[selected];

  return h.div
    .attr("data-slot", "base")
    .attr("data-filled", "true")
    .attr("data-has-value", selected === "" ? "false" : "true")
    .attr("data-has-label", "true")
    .class(SELECT_BASE)
    .children(
      h.div
        .attr("data-slot", "mainWrapper")
        .class("w-full flex flex-col")
        .children(
          h.div
            .attr("data-slot", "trigger")
            .class(SELECT_TRIGGER)
            .children(
              h.label
                .attr("data-slot", "label")
                .attr("id", "contact-type-label")
                .class(`${SELECT_LABEL} ${REQUIRED_MARK}`)
                .children("Request Type"),
              h.div
                .attr("data-slot", "innerWrapper")
                .class(SELECT_INNER)
                .children(
                  h.span
                    .attr("data-slot", "value")
                    .class(SELECT_VALUE)
                    .children(shown),
                ),
              chevron(h),
            ),
        ),
      h.select
        .attr("data-slot", "nativeSelect")
        .attr("aria-labelledby", "contact-type-label")
        .attr("required", "")
        .value(selected)
        .class(NATIVE_SELECT)
        .on("change", ({ value: next }) =>
          ContactMessage.UpdatedType({ value: next }),
        )
        .children(
          h.option
            .attr("value", "")
            .disabled(true)
            .children("Select a request type"),
          h.option
            .attr("value", SUPPORT_REQUEST_TYPES.SUPPORT)
            .children(
              SUPPORT_REQUEST_TYPE_LABELS[SUPPORT_REQUEST_TYPES.SUPPORT],
            ),
          h.option
            .attr("value", SUPPORT_REQUEST_TYPES.FEATURE)
            .children(
              SUPPORT_REQUEST_TYPE_LABELS[SUPPORT_REQUEST_TYPES.FEATURE],
            ),
        ),
    );
};

// ---------------------------------------------------------------------------
// Sidebar
// ---------------------------------------------------------------------------

const sidebar = (h: ContactH) =>
  h.div.class("grid gap-10").children(
    h.section.attr("aria-labelledby", "email-heading").children(
      h.h2
        .attr("id", "email-heading")
        .class(`mb-3 ${SIDEBAR_HEADING}`)
        .children("Get in Touch"),
      CONTACT_EMAIL_LINKS.map((link) =>
        h.a
          .key(link.label)
          .attr("href", link.href)
          .attr("target", link.external === true ? "_blank" : undefined)
          .attr(
            "rel",
            link.external === true ? "noopener noreferrer" : undefined,
          )
          .class(SIDEBAR_LINK)
          .children(contactIcon(h, link.icon, "size-5"), link.label),
      ),
    ),
    h.section.attr("aria-labelledby", "follow-heading").children(
      h.h2
        .attr("id", "follow-heading")
        .class(SIDEBAR_HEADING)
        .children("Socials"),
      h.div.class("mt-3 flex items-center gap-2 text-foreground-500").children(
        CONTACT_SOCIAL_LINKS.map((link) =>
          h.a
            .key(link.ariaLabel)
            .attr("aria-label", link.ariaLabel)
            .attr("href", link.href)
            .attr("target", "_blank")
            .attr("rel", "noopener noreferrer")
            .class(SOCIAL_LINK)
            .children(contactIcon(h, link.icon, "size-5")),
        ),
      ),
    ),
  );

// ---------------------------------------------------------------------------
// Form
// ---------------------------------------------------------------------------

/**
 * `Turnstile` from `@marsidev/react-turnstile`: the same explicit-render
 * widget in the `#cf-turnstile` box React renders for it. A script that cannot
 * load leaves the box empty; the submit then reports the verification failure
 * instead of posting without proof.
 */
export const MountTurnstile = Mount.make(
  "Marketing/MountTurnstile",
  { args: Schema.Struct({ siteKey: Schema.String }) },
  (node: HTMLElement, { siteKey }) =>
    Effect.tryPromise({
      try: () => renderTurnstile(node, siteKey),
      catch: (cause) => cause,
    }).pipe(
      Effect.orElseSucceed(() => undefined),
      Effect.as(Component.noop),
    ),
);

const notice = (h: ContactH, model: ContactModel) =>
  model.notice === ""
    ? null
    : h.p
        .attr("role", model.noticeKind === "success" ? "status" : "alert")
        .class(model.noticeKind === "success" ? SUCCESS : ALERT)
        .children(model.notice);

const contactForm = (
  h: ContactH,
  model: ContactModel,
  turnstileSiteKey: string,
  isVisitor: boolean,
) => {
  const emailError = model.emailTouched ? validateEmail(model.email) : null;
  const submitting = model.submitting;
  const siteKeyConfigured = turnstileSiteKey !== "";

  return h.form
    .attr("aria-labelledby", "inquiries-heading")
    .class(FORM)
    .on("submit", ContactMessage.PressedSubmit(), { preventDefault: true })
    .children(
      isVisitor
        ? h.div.class("grid gap-6 sm:grid-cols-2").children(
            field(h, {
              id: "contact-email",
              label: "Email",
              type: "email",
              placeholder: "Where we should reply",
              value: model.email,
              autoComplete: "email",
              required: true,
              error: emailError,
              onInput: (value) => ContactMessage.UpdatedEmail({ value }),
              onBlur: () => ContactMessage.BlurredEmail(),
            }),
            field(h, {
              id: "contact-name",
              label: "Name",
              placeholder: "Optional",
              value: model.name,
              autoComplete: "name",
              maxLength: 100,
              onInput: (value) => ContactMessage.UpdatedName({ value }),
            }),
          )
        : null,
      requestTypeSelect(h, model.type),
      field(h, {
        id: "contact-title",
        label: "Title",
        placeholder: "Brief description of your request",
        value: model.title,
        required: true,
        maxLength: FORM_VALIDATION.MAX_TITLE_LENGTH,
        onInput: (value) => ContactMessage.UpdatedTitle({ value }),
      }),
      descriptionField(h, model.description),
      isVisitor
        ? siteKeyConfigured
          ? h.div
              .attr("id", "cf-turnstile")
              .onMount(MountTurnstile({ siteKey: turnstileSiteKey }))
          : h.p
              .attr("role", "alert")
              .class(ALERT)
              .children(CONTACT_FORM_MESSAGES.NOT_CONFIGURED)
        : null,
      notice(h, model),
      h.div.class(SUBMIT_ROW).children(
        h.button
          .attr("type", "submit")
          .attr("data-react-aria-pressable", "true")
          .disabled(submitting || (isVisitor && !siteKeyConfigured))
          .class(BUTTON)
          .children(submitting ? "Submitting..." : "Submit"),
      ),
    );
};

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const ContactPageDef = Html.component({
  name: "MarketingContactPage",
  props: ContactProps,
  model: ContactModel,
  message: ContactMessage,
  queries: {
    user: { query: GetMarketingCurrentUser, args: () => ({}) },
  },
});

const preset = (value: string) => (isSupportRequestType(value) ? value : "");

export const ContactPageNoDeps = ContactPageDef.make({
  init: ($) => ({
    email: "",
    name: "",
    type: preset($.props.initialType),
    title: $.props.initialTitle,
    description: $.props.initialDescription,
    emailTouched: false,
    submitting: false,
    notice: "",
    noticeKind: "none",
  }),

  update: {
    UpdatedEmail: ($, { value }) =>
      $.evolve({ email: value, emailTouched: true }),
    UpdatedName: ($, { value }) => $.evolve({ name: value }),
    UpdatedType: ($, { value }) => $.evolve({ type: value }),
    UpdatedTitle: ($, { value }) => $.evolve({ title: value }),
    UpdatedDescription: ($, { value }) => $.evolve({ description: value }),
    BlurredEmail: ($) => $.evolve({ emailTouched: true }),
    PressedSubmit: ($) => {
      if ($.model.submitting) return $.model;
      const signedIn = isSignedIn(currentUserOf($.queries.user));
      if (!signedIn && validateEmail($.model.email) !== null) {
        return $.evolve({ emailTouched: true });
      }

      const { type, title, description } = $.model;
      if (!isSupportRequestType(type) || title === "" || description === "") {
        return $.evolve({
          notice: TOAST_MESSAGES.VALIDATION_ERROR,
          noticeKind: "error",
        });
      }
      if (title.trim().length < FORM_VALIDATION.MIN_TITLE_LENGTH) {
        return $.evolve({
          notice: TOAST_MESSAGES.TITLE_TOO_SHORT,
          noticeKind: "error",
        });
      }
      if (description.trim().length < FORM_VALIDATION.MIN_DESCRIPTION_LENGTH) {
        return $.evolve({
          notice: TOAST_MESSAGES.DESCRIPTION_TOO_SHORT,
          noticeKind: "error",
        });
      }

      const next = $.evolve({
        submitting: true,
        notice: "",
        noticeKind: "none",
      });

      return signedIn
        ? next.run(
            SubmitSignedInContactRequest.make({
              type,
              title: title.trim(),
              description: description.trim(),
            }),
          )
        : next.run(
            SubmitContactRequest.make({
              type,
              title: title.trim(),
              description: description.trim(),
              email: $.model.email.trim(),
              name: $.model.name.trim(),
            }),
          );
    },
    // `resetForm()` clears the hook's edits, so the route's presets show
    // again; `afterSubmit` clears the visitor's reply fields once the request
    // landed.
    SucceededRequest: ($, { message }) =>
      $.evolve({
        email: "",
        name: "",
        type: preset($.props.initialType),
        title: $.props.initialTitle,
        description: $.props.initialDescription,
        emailTouched: false,
        submitting: false,
        notice: message,
        noticeKind: "success",
      }),
    FailedRequest: ($, { message }) =>
      $.evolve({ submitting: false, notice: message, noticeKind: "error" }),
  },

  view: (h, model) =>
    h.div
      .class(PAGE)
      .children(
        h.header
          .class(HEADER)
          .children(
            h.h1.class(HEADING).children("Contact us"),
            h.p
              .class(SUBTITLE)
              .children(
                "Get in touch with our team for support, feature requests, or general inquiries.",
              ),
          ),
        h.section
          .class(CONTENT)
          .children(
            h.aside.class(SIDEBAR).children(sidebar(h)),
            h.section.children(
              h.h2
                .attr("id", "inquiries-heading")
                .class(INQUIRIES_HEADING)
                .children("Send us a message"),
              contactForm(
                h,
                model,
                h.props.turnstileSiteKey,
                !isSignedIn(currentUserOf(h.queries.user)),
              ),
            ),
          ),
      ),
});

export const ContactPage = ContactPageNoDeps.pipe(
  Component.provide([
    SubmitContactRequest.layer,
    SubmitSignedInContactRequest.layer,
    GetMarketingCurrentUser.layer,
  ]),
);
