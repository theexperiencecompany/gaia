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
  BUTTON_FLAT_PRIMARY,
  BUTTON_SM,
  SettingsChip,
  SettingsSpinner,
} from "./SettingsControls";
import {
  SettingsPage,
  SettingsRow,
  SettingsSection,
  SettingsShell,
} from "./SettingsLayout";

/**
 * `/settings/linked-accounts`, ported 1:1 from
 * `apps/web/src/features/settings/components/LinkedAccountsSettings.tsx`,
 * `config/botPlatforms.ts`, `hooks/useSetupStatus.ts` and
 * `features/pricing/hooks/useIsPaid.ts`.
 *
 * Parity notes:
 *
 * - The platform rows, the Connected badge, the Pro chip, the flat
 *   Connect/Disconnect buttons and the "How it works" list copy React's DOM
 *   and classes. The platform mark is React's `next/image` as a plain `img`.
 * - `handleConnect` opens an OAuth popup and polls it closed before refetching;
 *   `ConnectPlatform` does the same in its own fiber. Disconnect refetches
 *   through its invalidation, like `fetchPlatformLinks`.
 * - `useDeployment()` reads `/setup/status` only on self-host and otherwise
 *   assumes the hosted profile (`bills: true`). The Effect query asks every
 *   time and falls back to `bills: true` when the endpoint is absent, which is
 *   the same profile on hosted.
 * - `isLockedBehindPro` follows `useIsPaid`: unknown status is permissive and
 *   the backend enforces the gate.
 * - Not ported (React-only surface): `PhoneLinkModal` (the iMessage phone
 *   flow), the manual-auth toast, the upgrade modal behind a Pro row, and the
 *   success/error toasts. A Pro row therefore paints but does not connect.
 */

export const PlatformLinkEntry = Schema.Struct({
  connectedAt: Schema.NullOr(Schema.String),
  displayName: Schema.NullOr(Schema.String),
  platform: Schema.String,
  platformUserId: Schema.String,
  username: Schema.NullOr(Schema.String),
});

export type PlatformLinkEntry = typeof PlatformLinkEntry.Type;

export const PlatformLinksResponse = Schema.Struct({
  platform_links: Schema.Record(Schema.String, PlatformLinkEntry),
});

export type PlatformLinksResponse = typeof PlatformLinksResponse.Type;

export const Deployment = Schema.Struct({
  deployment: Schema.Struct({ bills: Schema.Boolean }),
});

export const SubscriptionStatus = Schema.Struct({ plan_type: Schema.String });

const ConnectResponse = Schema.Struct({
  action_link: Schema.NullOr(Schema.String),
  auth_type: Schema.String,
  auth_url: Schema.NullOr(Schema.String),
  contact_number: Schema.NullOr(Schema.String),
  instructions: Schema.NullOr(Schema.String),
});

const DisconnectResponse = Schema.Struct({});

export const SettingsLinkedAccountsModel = Schema.Struct({
  connectingPlatform: Schema.NullOr(Schema.String),
});

export type SettingsLinkedAccountsModel =
  typeof SettingsLinkedAccountsModel.Type;

export const SettingsLinkedAccountsMessage = UiSchema.TaggedEnum({
  PressedConnect: { platform: Schema.String },
  PressedDisconnect: { platform: Schema.String },
  FinishedConnect: { platform: Schema.String },
  FailedConnect: { platform: Schema.String, message: Schema.String },
  FinishedDisconnect: {},
  FailedDisconnect: { message: Schema.String },
});

type SettingsLinkedAccountsH = H<typeof SettingsLinkedAccountsMessage.Type>;

type PlatformConfig = {
  readonly id: string;
  readonly name: string;
  readonly image: string;
  readonly color: string;
  readonly description: string;
  readonly connectedDescription: string;
  readonly premium?: boolean;
  readonly requiresPhone?: boolean;
};

/** `PLATFORMS` from `LinkedAccountsSettings.tsx`, with the bot config inlined. */
const PLATFORMS: readonly PlatformConfig[] = [
  {
    id: "telegram",
    name: "Telegram",
    image: "/images/icons/macos/telegram.webp",
    color: "#0088cc",
    description: "Chat with GAIA on Telegram",
    connectedDescription: "Message your bot on Telegram to chat with GAIA",
  },
  {
    id: "whatsapp",
    name: "WhatsApp",
    image: "/images/icons/macos/whatsapp.webp",
    color: "#25D366",
    description: "Connect GAIA to WhatsApp (Beta)",
    connectedDescription: "Message GAIA on WhatsApp",
  },
  {
    id: "imessage",
    name: "iMessage",
    image: "/images/icons/macos/imessage.webp",
    color: "#34C759",
    description: "Text GAIA over iMessage (Pro)",
    connectedDescription: "Message GAIA from your iPhone or Mac",
    premium: true,
    requiresPhone: true,
  },
  {
    id: "slack",
    name: "Slack",
    image: "/images/icons/macos/slack.webp",
    color: "#4A154B",
    description: "Bring GAIA into your Slack workspace",
    connectedDescription: "Use /gaia in Slack to chat with GAIA",
  },
  {
    id: "discord",
    name: "Discord",
    image: "/images/icons/macos/discord.webp",
    color: "#5865F2",
    description: "Use GAIA directly from Discord servers and DMs",
    connectedDescription: "Use /gaia in Discord to chat with GAIA",
  },
];

export class GetPlatformLinks extends Query.Service<GetPlatformLinks>()(
  "Settings/GetPlatformLinks",
  {
    success: PlatformLinksResponse,
    error: ApiError,
    staleTime: "0 seconds",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return () =>
        api.request(
          "/platform-links",
          { method: "GET" },
          PlatformLinksResponse,
        );
    }),
  );
}

/** `/setup/status`'s deployment profile; absent on GAIA Cloud. */
export class GetDeployment extends Query.Service<GetDeployment>()(
  "Settings/GetDeployment",
  {
    success: Deployment,
    error: ApiError,
    staleTime: "30 seconds",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return () => api.request("/setup/status", { method: "GET" }, Deployment);
    }),
  );
}

export class GetSubscriptionStatus extends Query.Service<GetSubscriptionStatus>()(
  "Settings/GetSubscriptionStatus",
  {
    success: SubscriptionStatus,
    error: ApiError,
    staleTime: "1 minute",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return () =>
        api.request(
          "/payments/subscription-status",
          { method: "GET" },
          SubscriptionStatus,
        );
    }),
  );
}

const waitUntilClosed = (popup: Window): Effect.Effect<void> =>
  Effect.suspend(() =>
    popup.closed
      ? Effect.void
      : Effect.sleep("500 millis").pipe(
          Effect.flatMap(() => waitUntilClosed(popup)),
        ),
  );

export class ConnectPlatform extends Command.Service<ConnectPlatform>()(
  "Settings/ConnectPlatform",
  {
    args: { platform: Schema.String },
    success: SettingsLinkedAccountsMessage,
    invalidates: () => [GetPlatformLinks],
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return ({ platform }) =>
        api
          .request(
            `/platform-links/${encodeURIComponent(platform)}/connect`,
            { method: "POST", body: JSON.stringify({}) },
            ConnectResponse,
          )
          .pipe(
            Effect.matchEffect({
              onFailure: (error: ApiError) =>
                Effect.succeed(
                  SettingsLinkedAccountsMessage.FailedConnect({
                    platform,
                    message: error.message,
                  }),
                ),
              onSuccess: (
                response,
              ): Effect.Effect<typeof SettingsLinkedAccountsMessage.Type> => {
                if (response.auth_url !== null) {
                  return Effect.gen(function* () {
                    const popup = yield* Effect.sync(() => {
                      const width = 600;
                      const height = 700;
                      const left = window.screen.width / 2 - width / 2;
                      const top = window.screen.height / 2 - height / 2;
                      return window.open(
                        response.auth_url ?? "",
                        `Connect ${platform}`,
                        `width=${width},height=${height},left=${left},top=${top}`,
                      );
                    });
                    // The run stays pending until the popup closes, then its
                    // invalidation refetches the links, as React's poll does.
                    if (popup !== null) yield* waitUntilClosed(popup);
                    return SettingsLinkedAccountsMessage.FinishedConnect({
                      platform,
                    });
                  });
                }

                // contact_number opens React's PhoneLinkModal and manual auth
                // opens a toast; neither surface is ported, so the row simply
                // finishes and the list refetches.
                return Effect.succeed(
                  SettingsLinkedAccountsMessage.FinishedConnect({ platform }),
                );
              },
            }),
          );
    }),
  );
}

export class DisconnectPlatform extends Command.Service<DisconnectPlatform>()(
  "Settings/DisconnectPlatform",
  {
    args: { platform: Schema.String },
    success: SettingsLinkedAccountsMessage,
    invalidates: () => [GetPlatformLinks],
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return ({ platform }) =>
        api
          .request(
            `/platform-links/${encodeURIComponent(platform)}`,
            { method: "DELETE" },
            DisconnectResponse,
          )
          .pipe(
            Effect.match({
              onSuccess: () =>
                SettingsLinkedAccountsMessage.FinishedDisconnect(),
              onFailure: (error: ApiError) =>
                SettingsLinkedAccountsMessage.FailedDisconnect({
                  message: error.message,
                }),
            }),
          );
    }),
  );
}

const platformButton = (
  h: SettingsLinkedAccountsH,
  platform: PlatformConfig,
  isConnected: boolean,
  locked: boolean,
  disabled: boolean,
  connecting: boolean,
) =>
  h.button
    .attr("type", "button")
    .disabled(disabled)
    .class(
      `${BUTTON_BASE} ${BUTTON_SM.replace("text-tiny", "text-xs")} ${
        isConnected ? BUTTON_FLAT_DANGER : BUTTON_FLAT_PRIMARY
      }${disabled ? ` ${BUTTON_DISABLED}` : ""}`,
    )
    .on(
      "click",
      isConnected
        ? SettingsLinkedAccountsMessage.PressedDisconnect({
            platform: platform.id,
          })
        : locked
          ? // The upgrade modal is React-only, so a Pro row paints but does not
            // start a connection it cannot complete.
            () => undefined
          : SettingsLinkedAccountsMessage.PressedConnect({
              platform: platform.id,
            }),
    )
    .children(
      connecting ? SettingsSpinner(h) : null,
      isConnected ? "Disconnect" : "Connect",
    );

const Section = (
  h: SettingsLinkedAccountsH,
  model: SettingsLinkedAccountsModel,
  links: PlatformLinksResponse["platform_links"],
  loading: boolean,
  locked: (platform: PlatformConfig) => boolean,
) =>
  SettingsPage(h, [
    SettingsSection(h, {
      description:
        "Connect your messaging platforms to use GAIA from anywhere.",
      children: PLATFORMS.map((platform) => {
        const link = links[platform.id];
        const isConnected = link?.platformUserId != null;
        const userLabel = link?.displayName
          ? `${link.displayName}${link.username ? ` (@${link.username})` : ""}`
          : link?.username
            ? `@${link.username}`
            : undefined;
        const isLocked = locked(platform);
        const connecting = model.connectingPlatform === platform.id;
        const disabled = loading || model.connectingPlatform !== null;

        return SettingsRow(h, {
          label: platform.name,
          description: isConnected
            ? userLabel
              ? `${platform.connectedDescription} · ${userLabel}`
              : platform.connectedDescription
            : platform.description,
          icon: h.img
            .attr("src", platform.image)
            .attr("alt", platform.name)
            .attr("width", "36")
            .attr("height", "36")
            .class("rounded-xl"),
          children: [
            h.div
              .class("flex items-center gap-3")
              .children(
                isLocked ? SettingsChip(h, "Pro", "warning") : null,
                isConnected
                  ? h.span
                      .class(
                        "flex items-center gap-1 rounded-full bg-emerald-500/15 px-2 py-0.5 text-xs font-medium text-emerald-400",
                      )
                      .children(
                        h.span.class("h-1.5 w-1.5 rounded-full bg-emerald-400"),
                        "Connected",
                      )
                  : null,
                platformButton(
                  h,
                  platform,
                  isConnected,
                  isLocked,
                  disabled,
                  connecting,
                ),
              ),
          ],
        });
      }),
    }),
    SettingsSection(h, {
      title: "How it works",
      children: [
        h.div
          .class("px-4 py-3.5")
          .children(
            h.ul
              .class("space-y-1.5 text-sm text-zinc-400")
              .children(
                h.li
                  .class("flex items-start gap-2")
                  .children(
                    h.span.class("mt-0.5 text-zinc-600").children("•"),
                    "Connect your account using the button above",
                  ),
                h.li
                  .class("flex items-start gap-2")
                  .children(
                    h.span.class("mt-0.5 text-zinc-600").children("•"),
                    "Use ",
                    h.code
                      .class(
                        "rounded bg-zinc-800 px-1 py-0.5 text-xs text-zinc-300",
                      )
                      .children("/gaia"),
                    " in Discord or Slack, or just message the Telegram, WhatsApp, or iMessage bot",
                  ),
                h.li
                  .class("flex items-start gap-2")
                  .children(
                    h.span.class("mt-0.5 text-zinc-600").children("•"),
                    "All conversations sync with your GAIA account",
                  ),
                h.li
                  .class("flex items-start gap-2")
                  .children(
                    h.span.class("mt-0.5 text-zinc-600").children("•"),
                    "Disconnect anytime from this page",
                  ),
              ),
          ),
      ],
    }),
  ]);

const SettingsLinkedAccountsDef = Html.component({
  name: "SettingsLinkedAccountsPage",
  model: SettingsLinkedAccountsModel,
  message: SettingsLinkedAccountsMessage,
  queries: {
    links: { query: GetPlatformLinks, args: () => ({}) },
    deployment: { query: GetDeployment, args: () => ({}) },
    subscription: { query: GetSubscriptionStatus, args: () => ({}) },
  },
});

export const SettingsLinkedAccountsPageNoDeps = SettingsLinkedAccountsDef.make({
  init: () => ({ connectingPlatform: null }),

  update: {
    PressedConnect: ($, { platform }) =>
      $.evolve({ connectingPlatform: platform }).run(
        ConnectPlatform.make({ platform }),
      ),
    PressedDisconnect: ($, { platform }) =>
      $.run(DisconnectPlatform.make({ platform })),
    FinishedConnect: ($) => $.evolve({ connectingPlatform: null }),
    FailedConnect: ($) => $.evolve({ connectingPlatform: null }),
    FinishedDisconnect: ($) => $.model,
    FailedDisconnect: ($) => $.model,
  },

  view: (h, model) => {
    const links = AsyncResult.match(h.queries.links, {
      onInitial: () => ({}) as PlatformLinksResponse["platform_links"],
      onFailure: () => ({}) as PlatformLinksResponse["platform_links"],
      onSuccess: ({ value }) => value.platform_links,
    });
    const loading = AsyncResult.isInitial(h.queries.links);
    const billingEnabled = AsyncResult.match(h.queries.deployment, {
      // `useDeployment` defaults to the hosted profile while loading.
      onInitial: () => true,
      onFailure: () => true,
      onSuccess: ({ value }) => value.deployment.bills,
    });
    const subscription = AsyncResult.match(h.queries.subscription, {
      onInitial: () => ({ known: false, paid: false }),
      onFailure: () => ({ known: false, paid: false }),
      onSuccess: ({ value }) => ({
        known: true,
        paid: value.plan_type === "pro",
      }),
    });
    const locked = (platform: PlatformConfig) =>
      billingEnabled &&
      platform.premium === true &&
      subscription.known &&
      !subscription.paid;

    return SettingsShell(h, Section(h, model, links, loading, locked));
  },
});

export const SettingsLinkedAccountsPage = SettingsLinkedAccountsPageNoDeps.pipe(
  Component.provide([
    GetPlatformLinks.layer,
    GetDeployment.layer,
    GetSubscriptionStatus.layer,
    ConnectPlatform.layer,
    DisconnectPlatform.layer,
  ]),
);
