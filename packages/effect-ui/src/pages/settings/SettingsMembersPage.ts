import { Command, Component, Query, UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Effect, Schema } from "effect";
import { AsyncResult } from "effect/reactivity";
import { Api, ApiError } from "../../services/Api";
import {
  BUTTON_BASE,
  BUTTON_DISABLED,
  BUTTON_FLAT_DANGER,
  BUTTON_ICON_LIGHT_SM,
  BUTTON_SM,
  BUTTON_SOLID_PRIMARY,
  INPUT_BASE_CLASS,
  INPUT_CLASS,
  INPUT_INNER_WRAPPER_CLASS,
  INPUT_MAIN_WRAPPER_CLASS,
  INPUT_WRAPPER_SM_CLASS,
  SettingsChip,
  SettingsSkeleton,
  SettingsSpinner,
  SettingsSwitch,
} from "./SettingsControls";
import {
  SettingsPage,
  SettingsRow,
  SettingsSection,
  SettingsShell,
} from "./SettingsLayout";

/**
 * `/settings/members`, ported 1:1 from
 * `apps/web/src/features/settings/components/MembersSettings.tsx`,
 * `members/InviteLinksSection.tsx`, `members/MemberListSection.tsx`,
 * `hooks/useMembers.ts` and `api/membersApi.ts`.
 *
 * Parity notes:
 *
 * - `SettingsSection`, `SettingsRow`, the Switch, Chip, Skeleton and the
 *   Button/Input class lists are the same ones React renders; see
 *   `SettingsLayout` and `SettingsControls`.
 * - `useMembers` refetches its overview after every mutation. Each Command
 *   here invalidates `GetMembers` on exit and tracks the in-flight row in the
 *   Model, so the create/revoke buttons keep React's loading state.
 * - Not ported: the `ConfirmationDialog` behind "Remove" and the
 *   `ConfirmationDialog` in `MemberListSection`'s body. The Remove button is
 *   painted for parity with no handler, like the Account page's Sign out. Its
 *   action stays in React until the dialog is ported.
 * - Not ported (React-only surface): the API layer's toasts, and the
 *   clipboard fallback for browsers without `navigator.clipboard`.
 */

export const Invite = Schema.Struct({
  created_at: Schema.NullOr(Schema.String),
  expires_at: Schema.String,
  id: Schema.String,
});

export type Invite = typeof Invite.Type;

export const Member = Schema.Struct({
  created_at: Schema.NullOr(Schema.String),
  email: Schema.NullOr(Schema.String),
  name: Schema.NullOr(Schema.String),
  role: Schema.Literals(["admin", "member"]),
  user_id: Schema.String,
});

export type Member = typeof Member.Type;

export const MembersOverview = Schema.Struct({
  invites: Schema.Array(Invite),
  members: Schema.Array(Member),
  registration_policy: Schema.Literals(["invite_only", "open"]),
});

export type MembersOverview = typeof MembersOverview.Type;

const InviteCreated = Schema.Struct({
  invite: Invite,
  token: Schema.String,
});

export const SettingsMembersModel = Schema.Struct({
  newLink: Schema.NullOr(Schema.String),
  revokingInviteId: Schema.NullOr(Schema.String),
});

export type SettingsMembersModel = typeof SettingsMembersModel.Type;

export const SettingsMembersMessage = UiSchema.TaggedEnum({
  PressedCreateInvite: {},
  CreatedInviteLink: { link: Schema.String },
  FailedCreateInvite: { message: Schema.String },
  PressedRevokeInvite: { inviteId: Schema.String },
  RevokedInvite: {},
  FailedRevokeInvite: { message: Schema.String },
  ChangedRegistrationPolicy: {
    policy: Schema.Literals(["invite_only", "open"]),
  },
  SavedRegistrationPolicy: {},
  FailedRegistrationPolicy: { message: Schema.String },
  PressedCopyInvite: { link: Schema.String },
  CopiedInvite: {},
});

type SettingsMembersH = H<typeof SettingsMembersMessage.Type>;

/** `formatRelativeDate` from `utils/date/dateUtils.ts`. */
const formatRelativeDate = (dateString: string): string => {
  const date = new Date(dateString);
  return Number.isNaN(date.getTime())
    ? dateString
    : date.toLocaleDateString("en-US", {
        year: "numeric",
        month: "long",
        day: "numeric",
      });
};

/** `inviteLink` from `hooks/useMembers.ts`. */
const inviteLink = (token: string): string => {
  const origin = typeof window === "undefined" ? "" : window.location.origin;
  return `${origin}/signup?invite=${encodeURIComponent(token)}`;
};

export class GetMembers extends Query.Service<GetMembers>()(
  "Settings/GetMembers",
  {
    success: MembersOverview,
    error: ApiError,
    staleTime: "0 seconds",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return () => api.request("/members", { method: "GET" }, MembersOverview);
    }),
  );
}

export class CreateInvite extends Command.Service<CreateInvite>()(
  "Settings/CreateInvite",
  {
    success: SettingsMembersMessage,
    invalidates: () => [GetMembers],
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return () =>
        api.request("/members/invites", { method: "POST" }, InviteCreated).pipe(
          Effect.match({
            onSuccess: ({ token }) =>
              SettingsMembersMessage.CreatedInviteLink({
                link: inviteLink(token),
              }),
            onFailure: (error: ApiError) =>
              SettingsMembersMessage.FailedCreateInvite({
                message: error.message,
              }),
          }),
        );
    }),
  );
}

export class RevokeInvite extends Command.Service<RevokeInvite>()(
  "Settings/RevokeInvite",
  {
    args: { inviteId: Schema.String },
    success: SettingsMembersMessage,
    invalidates: () => [GetMembers],
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return ({ inviteId }) =>
        api
          .request(
            `/members/invites/${encodeURIComponent(inviteId)}`,
            { method: "DELETE" },
            Schema.Struct({}),
          )
          .pipe(
            Effect.match({
              onSuccess: () => SettingsMembersMessage.RevokedInvite(),
              onFailure: (error: ApiError) =>
                SettingsMembersMessage.FailedRevokeInvite({
                  message: error.message,
                }),
            }),
          );
    }),
  );
}

export class SetRegistrationPolicy extends Command.Service<SetRegistrationPolicy>()(
  "Settings/SetRegistrationPolicy",
  {
    args: { policy: Schema.Literals(["invite_only", "open"]) },
    success: SettingsMembersMessage,
    invalidates: () => [GetMembers],
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return ({ policy }) =>
        api
          .request(
            "/members/registration",
            { method: "PUT", body: JSON.stringify({ policy }) },
            Schema.Struct({ policy: Schema.Literals(["invite_only", "open"]) }),
          )
          .pipe(
            Effect.match({
              onSuccess: () => SettingsMembersMessage.SavedRegistrationPolicy(),
              onFailure: (error: ApiError) =>
                SettingsMembersMessage.FailedRegistrationPolicy({
                  message: error.message,
                }),
            }),
          );
    }),
  );
}

/** The invite link's copy button; React's `copyFieldText` with no fallback. */
export class CopyInviteLink extends Command.Service<CopyInviteLink>()(
  "Settings/CopyInviteLink",
  {
    args: { link: Schema.String },
    success: SettingsMembersMessage,
  },
) {
  static readonly layer = this.toLayer(({ link }) =>
    Effect.tryPromise({
      try: () => navigator.clipboard.writeText(link),
      catch: () => undefined,
    }).pipe(
      Effect.match({
        onSuccess: () => SettingsMembersMessage.CopiedInvite(),
        onFailure: () => SettingsMembersMessage.CopiedInvite(),
      }),
    ),
  );
}

const UserAddIcon = (h: SettingsMembersH) =>
  h.svg
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("width", "16")
    .attr("height", "16")
    .attr("viewBox", "0 0 24 24")
    .attr("fill", "currentColor")
    .attr("stroke", "none")
    .attr("stroke-width", "0")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round")
    .attr("aria-hidden", "true")
    .children(
      [
        "M17.25 12.75C17.8023 12.75 18.25 13.1977 18.25 13.75V16.25H20.75C21.3023 16.25 21.75 16.6977 21.75 17.25C21.75 17.8023 21.3023 18.25 20.75 18.25H18.25V20.75C18.25 21.3023 17.8023 21.75 17.25 21.75C16.6977 21.75 16.25 21.3023 16.25 20.75L16.25 18.25H13.75C13.1977 18.25 12.75 17.8023 12.75 17.25C12.75 16.6977 13.1977 16.25 13.75 16.25H16.25L16.25 13.75C16.25 13.1977 16.6977 12.75 17.25 12.75Z",
        "M15 20.75H3C2.58579 20.75 2.25 20.4142 2.25 20C2.25 16.3234 4.81022 13.2447 8.2451 12.4495C6.20857 11.7274 4.75 9.78405 4.75 7.5C4.75 4.60051 7.1005 2.25 10 2.25C12.8995 2.25 15.25 4.60051 15.25 7.5C15.25 9.78405 13.7914 11.7274 11.7549 12.4495C12.9712 12.7311 14.0779 13.299 15 14.0784V15H13.75C12.5074 15 11.5 16.0074 11.5 17.25C11.5 18.4926 12.5074 19.5 13.75 19.5H15V20.75Z",
      ].map((d) => h.path.key(d).attr("d", d)),
    );

const CopyIcon = (h: SettingsMembersH) =>
  h.svg
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("width", "16")
    .attr("height", "16")
    .attr("viewBox", "0 0 24 24")
    .attr("fill", "currentColor")
    .attr("stroke", "none")
    .attr("stroke-width", "0")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round")
    .attr("aria-hidden", "true")
    .children(
      [
        "M16.0549 8.25C17.4225 8.24998 18.5248 8.24996 19.3918 8.36652C20.2919 8.48754 21.0497 8.74643 21.6517 9.34835C22.2536 9.95027 22.5125 10.7081 22.6335 11.6083C22.75 12.4752 22.75 13.5775 22.75 14.9451V14.9451V16.0549V16.0549C22.75 17.4225 22.75 18.5248 22.6335 19.3918C22.5125 20.2919 22.2536 21.0497 21.6517 21.6517C21.0497 22.2536 20.2919 22.5125 19.3918 22.6335C18.5248 22.75 17.4225 22.75 16.0549 22.75H16.0549H14.9451H14.9451C13.5775 22.75 12.4752 22.75 11.6082 22.6335C10.7081 22.5125 9.95027 22.2536 9.34835 21.6516C8.74643 21.0497 8.48754 20.2919 8.36652 19.3918C8.24996 18.5248 8.24998 17.4225 8.25 16.0549V16.0549V14.9451V14.9451C8.24998 13.5775 8.24996 12.4752 8.36652 11.6082C8.48754 10.7081 8.74643 9.95027 9.34835 9.34835C9.95027 8.74643 10.7081 8.48754 11.6083 8.36652C12.4752 8.24996 13.5775 8.24998 14.9451 8.25H14.9451H16.0549H16.0549Z",
        "M6.75 14.8569C6.74991 13.5627 6.74983 12.3758 6.8799 11.4084C7.0232 10.3425 7.36034 9.21504 8.28769 8.28769C9.21504 7.36034 10.3425 7.0232 11.4084 6.8799C12.3758 6.74983 13.5627 6.74991 14.8569 6.75L17.0931 6.75C17.3891 6.75 17.5371 6.75 17.6261 6.65419C17.7151 6.55838 17.7045 6.4142 17.6833 6.12584C17.6648 5.87546 17.6412 5.63892 17.6111 5.41544C17.4818 4.45589 17.2232 3.6585 16.6718 2.98663C16.4744 2.74612 16.2539 2.52558 16.0134 2.3282C15.3044 1.74638 14.4557 1.49055 13.4248 1.36868C12.4205 1.24998 11.1512 1.24999 9.54893 1.25H9.45109C7.84883 1.24999 6.57947 1.24998 5.57525 1.36868C4.54428 1.49054 3.69558 1.74638 2.98663 2.3282C2.74612 2.52558 2.52558 2.74612 2.3282 2.98663C1.74638 3.69558 1.49055 4.54428 1.36868 5.57525C1.24998 6.57947 1.24999 7.84882 1.25 9.45108V9.54891C1.24999 11.1512 1.24998 12.4205 1.36868 13.4247C1.49054 14.4557 1.74638 15.3044 2.3282 16.0134C2.52558 16.2539 2.74612 16.4744 2.98663 16.6718C3.6585 17.2232 4.45589 17.4818 5.41544 17.6111C5.63892 17.6412 5.87546 17.6648 6.12584 17.6833C6.4142 17.7045 6.55838 17.7151 6.65419 17.6261C6.75 17.5371 6.75 17.3891 6.75 17.0931V14.8569Z",
      ].map((d) => h.path.key(d).attr("d", d)),
    );

const buttonClass = (base: string, loading: boolean, extra = "") =>
  `${BUTTON_BASE} ${BUTTON_SM} ${base}${extra === "" ? "" : ` ${extra}`}${
    loading ? ` ${BUTTON_DISABLED}` : ""
  }`;

const memberDescription = (member: Member): string => {
  const joined = member.created_at
    ? ` · Joined ${formatRelativeDate(member.created_at)}`
    : "";
  return `${member.email ?? ""}${joined}`;
};

const inviteInput = (h: SettingsMembersH, model: SettingsMembersModel) =>
  model.newLink === null
    ? null
    : h.div.class("px-4 py-3.5").children(
        h.div
          .class(INPUT_BASE_CLASS)
          .attr("data-has-label", "false")
          .attr("data-has-value", "true")
          .children(
            h.div.class(INPUT_MAIN_WRAPPER_CLASS).children(
              h.div.class(INPUT_WRAPPER_SM_CLASS).children(
                h.div.class(INPUT_INNER_WRAPPER_CLASS).children(
                  h.input
                    .attr("type", "text")
                    .attr("aria-label", "New invite link")
                    .attr("readonly", "")
                    .attr("data-has-end-content", "true")
                    .value(model.newLink)
                    .class(INPUT_CLASS),
                  h.button
                    .attr("type", "button")
                    .attr("aria-label", "Copy invite link")
                    .class(
                      `${BUTTON_BASE} ${BUTTON_SM} ${BUTTON_ICON_LIGHT_SM}`,
                    )
                    .on(
                      "click",
                      SettingsMembersMessage.PressedCopyInvite({
                        link: model.newLink,
                      }),
                    )
                    .children(CopyIcon(h)),
                ),
              ),
            ),
          ),
      );

const Section = (
  h: SettingsMembersH,
  model: SettingsMembersModel,
  overview: MembersOverview,
) => {
  const creating = h.isRunning(CreateInvite);
  const savingPolicy = h.isRunning(SetRegistrationPolicy);

  return SettingsPage(h, [
    h.div.children(
      h.h2.class("text-lg font-medium text-white").children("Members"),
      h.p
        .class("mt-1 text-sm leading-relaxed text-zinc-400")
        .children(
          "Everyone here gets their own chats, tasks and connected apps. AI provider keys are shared, and only you can change them.",
        ),
    ),
    SettingsSection(h, {
      title: "Sign-up",
      children: [
        SettingsRow(h, {
          label: "Open sign-up",
          description:
            "Anyone who can reach this GAIA can create an account. When off, people need an invite link.",
          children: [
            SettingsSwitch(h, {
              ariaLabel: "Open sign-up",
              selected: overview.registration_policy === "open",
              disabled: savingPolicy,
              onChange: (open) =>
                SettingsMembersMessage.ChangedRegistrationPolicy({
                  policy: open ? "open" : "invite_only",
                }),
            }),
          ],
        }),
      ],
    }),
    SettingsSection(h, {
      title: "Invite links",
      description:
        "Each link lets one person create an account. Links expire after 7 days.",
      children: [
        SettingsRow(h, {
          label: "New invite link",
          description: "You can only copy a link right after you create it.",
          children: [
            h.button
              .attr("type", "button")
              .disabled(creating)
              .class(buttonClass(BUTTON_SOLID_PRIMARY, creating))
              .on("click", SettingsMembersMessage.PressedCreateInvite())
              .children(
                UserAddIcon(h),
                creating ? SettingsSpinner(h) : null,
                "Create link",
              ),
          ],
        }),
        inviteInput(h, model),
        ...overview.invites.map((invite) =>
          SettingsRow(h, {
            label: "Unused invite link",
            description: `Expires ${formatRelativeDate(invite.expires_at)}`,
            children: [
              h.button
                .attr("type", "button")
                .disabled(model.revokingInviteId === invite.id)
                .class(
                  buttonClass(
                    BUTTON_FLAT_DANGER,
                    model.revokingInviteId === invite.id,
                  ),
                )
                .on(
                  "click",
                  SettingsMembersMessage.PressedRevokeInvite({
                    inviteId: invite.id,
                  }),
                )
                .children(
                  model.revokingInviteId === invite.id
                    ? [SettingsSpinner(h), "Revoke"]
                    : "Revoke",
                ),
            ],
          }),
        ),
      ],
    }),
    SettingsSection(h, {
      title: "People",
      children: overview.members.map((member) =>
        SettingsRow(h, {
          label: member.name ?? member.email ?? member.user_id,
          description: memberDescription(member),
          children:
            member.role === "admin"
              ? SettingsChip(h, "Admin", "default")
              : // The confirmation dialog is React-only; painted for parity.
                h.button
                  .attr("type", "button")
                  .class(`${BUTTON_BASE} ${BUTTON_SM} ${BUTTON_FLAT_DANGER}`)
                  .children("Remove"),
        }),
      ),
    }),
  ]);
};

const SettingsMembersDef = Html.component({
  name: "SettingsMembersPage",
  model: SettingsMembersModel,
  message: SettingsMembersMessage,
  queries: {
    members: { query: GetMembers, args: () => ({}) },
  },
});

export const SettingsMembersPageNoDeps = SettingsMembersDef.make({
  init: () => ({ newLink: null, revokingInviteId: null }),

  update: {
    PressedCreateInvite: ($) => $.run(CreateInvite.make()),
    CreatedInviteLink: ($, { link }) => $.evolve({ newLink: link }),
    FailedCreateInvite: ($) => $.model,
    PressedRevokeInvite: ($, { inviteId }) =>
      $.evolve({ revokingInviteId: inviteId }).run(
        RevokeInvite.make({ inviteId }),
      ),
    RevokedInvite: ($) => $.evolve({ revokingInviteId: null }),
    FailedRevokeInvite: ($) => $.evolve({ revokingInviteId: null }),
    ChangedRegistrationPolicy: ($, { policy }) =>
      $.run(SetRegistrationPolicy.make({ policy })),
    SavedRegistrationPolicy: ($) => $.model,
    FailedRegistrationPolicy: ($) => $.model,
    PressedCopyInvite: ($, { link }) => $.run(CopyInviteLink.make({ link })),
    CopiedInvite: ($) => $.model,
  },

  view: (h, model) =>
    SettingsShell(
      h,
      AsyncResult.match(h.queries.members, {
        onInitial: () =>
          SettingsPage(h, [
            h.div.children(
              h.h2.class("text-lg font-medium text-white").children("Members"),
              h.p
                .class("mt-1 text-sm leading-relaxed text-zinc-400")
                .children(
                  "Everyone here gets their own chats, tasks and connected apps. AI provider keys are shared, and only you can change them.",
                ),
            ),
            SettingsSkeleton(h, "h-40 rounded-2xl"),
          ]),
        onFailure: () =>
          SettingsPage(h, [
            h.div.children(
              h.h2.class("text-lg font-medium text-white").children("Members"),
              h.p
                .class("mt-1 text-sm leading-relaxed text-zinc-400")
                .children(
                  "Everyone here gets their own chats, tasks and connected apps. AI provider keys are shared, and only you can change them.",
                ),
            ),
            h.p
              .class("text-sm text-red-400")
              .children("Could not load members."),
          ]),
        onSuccess: ({ value }) => Section(h, model, value),
      }),
    ),
});

export const SettingsMembersPage = SettingsMembersPageNoDeps.pipe(
  Component.provide([
    GetMembers.layer,
    CreateInvite.layer,
    RevokeInvite.layer,
    SetRegistrationPolicy.layer,
    CopyInviteLink.layer,
  ]),
);
