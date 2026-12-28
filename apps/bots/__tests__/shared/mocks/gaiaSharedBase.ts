/**
 * Shared @gaia/shared mock factory for bot adapter tests.
 *
 * All adapter tests mock @gaia/shared/bots identically except for platform name,
 * STREAMING_DEFAULTS, and platform-specific converters. This factory avoids
 * duplicating the common ~40-line BaseBotAdapter stub across every test file.
 *
 * Usage in a test file:
 *
 *   vi.mock("@gaia/shared/bots", async () => {
 *     const { makeGaiaSharedMock } = await import("../shared/mocks/gaiaSharedBase");
 *     return makeGaiaSharedMock("whatsapp", {
 *       streamingDefaults: { whatsapp: { editIntervalMs: 2000, streaming: false, platform: "whatsapp" } },
 *       converters: { convertToWhatsAppMarkdown: vi.fn((t: string) => t) },
 *       defaultCardText: "*GAIA Help*\nUse /gaia to chat",
 *     });
 *   });
 */

import { vi } from "vitest";
import {
  type AnalyticsId,
  platformIdentity,
} from "../../../../../libs/shared/ts/src/analytics";
import { ArrivalOrder } from "../../../../../libs/shared/ts/src/bots/adapter/arrival-order";
import * as cardInvoke from "../../../../../libs/shared/ts/src/bots/cards/invoke";
import {
  codeMarkdown,
  listMarkdown,
  quoteMarkdown,
} from "../../../../../libs/shared/ts/src/bots/cards/render-text";
import { neverReopened } from "../../../../../libs/shared/ts/src/bots/conversation/delivery-options";
import {
  answerLinkOffer,
  consumeInboundLinkCode,
  openLinkCode,
} from "../../../../../libs/shared/ts/src/bots/link-codes";
import {
  escapeHtml,
  escapeHtmlAttr,
} from "../../../../../libs/shared/ts/src/bots/utils/formatters";
import { REACTION_OUTCOME } from "../../../../../libs/shared/ts/src/bots/utils/reaction-outcome";
import { postAndFollowSpy } from "./postAndFollow";

interface GaiaSharedMockOptions {
  /** Per-platform streaming configuration object */
  streamingDefaults: Record<string, unknown>;
  /** Platform-specific converter mocks to merge into the returned object */
  converters?: Record<string, unknown>;
  /** Return value of the renderCardText mock */
  defaultCardText?: string;
}

/**
 * Creates the @gaia/shared/bots mock object with a BaseBotAdapter stub and shared
 * helper mocks. Callers supply platform-specific overrides.
 */
export function makeGaiaSharedMock(
  platform: string,
  options: GaiaSharedMockOptions,
): Record<string, unknown> {
  const {
    streamingDefaults,
    converters = {},
    defaultCardText = "**GAIA**\nHello",
  } = options;

  const formatBotErrorImpl = (err: unknown): string =>
    err instanceof Error ? `Error: ${err.message}` : "Something went wrong";

  const BaseBotAdapter = class {
    platform = platform;
    gaia = { getPricingUrl: () => "https://gaia.test/pricing" };
    config = {};
    commands = new Map();
    analytics = undefined;

    /** Mirrors the real base class: identity-bound analytics for shared helpers. */
    protected async analyticsFor(platformUserId: string) {
      return {
        client: this.analytics,
        distinctId: await this.resolveDistinctId(platformUserId),
      };
    }

    /** Unlinked-user path — adapter tests assert routing, not identity. */
    protected async resolveDistinctId(
      platformUserId: string,
    ): Promise<AnalyticsId> {
      return platformIdentity(this.platform, platformUserId);
    }

    protected async dispatchCommand(
      name: string,
      target: {
        sendEphemeral: (
          t: string,
        ) => Promise<{ id: string; edit: (t: string) => Promise<void> }>;
      },
      args: Record<string, string | number | boolean | undefined> = {},
      rawText?: string,
    ) {
      this.arrivals.release();
      const cmd = (
        this.commands as Map<string, { execute: (p: unknown) => Promise<void> }>
      ).get(name);
      if (!cmd) {
        await target.sendEphemeral(`Unknown command: /${name}`);
        return;
      }
      try {
        await cmd.execute({ gaia: this.gaia, target, ctx: {}, args, rawText });
      } catch (error) {
        const errMsg = formatBotErrorImpl(error);
        try {
          await target.sendEphemeral(errMsg);
        } catch {
          // Target may be expired
        }
      }
    }

    /** The real arrival order, so adapter tests assert the order posts are sent in. */
    protected readonly arrivals = new ArrivalOrder();

    /** Records the post in arrival order; tests drive the surface and auth handler it was handed. */
    protected postAndFollow(
      ...args: Parameters<typeof postAndFollowSpy>
    ): Promise<void> {
      return this.arrivals.post(() => postAndFollowSpy(...args));
    }

    protected buildContext(userId: string, channelId?: string) {
      return { platform: this.platform, platformUserId: userId, channelId };
    }

    // Base helpers stubbed with real-ish behavior so adapter tests exercise the
    // adapter's own wiring; real implementations are covered by shared tests.

    private readonly _welcomed = new Set<string>();
    /** Mirrors the real base: asked fresh each time, a failed check is `unknown`. */
    protected async linkState(
      userId: string,
    ): Promise<"linked" | "unlinked" | "unknown"> {
      try {
        const status = await (
          this.gaia as unknown as {
            checkAuthStatus: (
              platform: string,
              id: string,
            ) => Promise<{ authenticated: boolean }>;
          }
        ).checkAuthStatus(this.platform, userId);
        return status.authenticated ? "linked" : "unlinked";
      } catch {
        return "unknown";
      }
    }
    protected linkCodeSender(target: { userId: string }) {
      return {
        gaia: this.gaia,
        target,
        linkState: () => this.linkState(target.userId),
        knownLinked: () => false,
      };
    }
    protected shouldSendWelcome(userId: string): boolean {
      if (this._welcomed.has(userId)) return false;
      this._welcomed.add(userId);
      return true;
    }

    protected startTypingIndicator(
      sendTyping: () => Promise<unknown>,
      _refreshMs: number,
    ): () => void {
      void sendTyping().catch(() => {
        /* typing is fire-and-forget in tests */
      });
      return () => {
        /* no-op stop function */
      };
    }

    // Default: route media to a chat turn with no attachments. Tests that care
    // about a specific outcome (upload, transcribe, reject) override this via
    // (adapter as ...).resolveIncomingMedia.mockResolvedValueOnce(...).
    resolveIncomingMedia = vi.fn(
      async (items: { media: { caption?: string } }[]) => ({
        notice: "",
        text: items[0]?.media.caption ?? "media",
        attachments: [] as unknown[],
      }),
    );
  };

  const createBotLogger = vi.fn(() => ({
    debug: vi.fn(),
    info: vi.fn(),
    warn: vi.fn(),
    error: vi.fn(),
  }));

  const hashLogIdentifier = vi.fn(
    (value: string | number | undefined | null) => {
      if (value === undefined || value === null) return undefined;
      return `h_${String(value)}`;
    },
  );

  const sanitizeErrorForLog = vi.fn((error: unknown) => {
    if (error instanceof Error) {
      return { error_type: error.name, error: error.message };
    }
    return { error_type: "Unknown", error: String(error) };
  });

  const wideLog = {
    set: vi.fn(),
    setNs: vi.fn(),
    warning: vi.fn(),
    error: vi.fn(),
    audit: vi.fn(),
    getTraceId: vi.fn(() => undefined),
  };

  return {
    BaseBotAdapter,
    createBotLogger,
    hashLogIdentifier,
    sanitizeErrorForLog,
    setPlatformConnected: vi.fn(),
    wideLog,
    withWideEvent: vi.fn(
      (_task: string, _fields: unknown, fn: () => Promise<unknown>) => fn(),
    ),
    formatBotError: vi.fn((err: unknown) =>
      err instanceof Error ? `Error: ${err.message}` : "Something went wrong",
    ),
    STREAMING_DEFAULTS: streamingDefaults,
    neverReopened,
    // Shared non-streaming chokepoint; mocked as identity here (returns raw text) —
    // real conversion is covered by the shared formatters tests.
    renderForPlatform: vi.fn((text: string) => text),
    renderCardText: vi.fn().mockReturnValue(defaultCardText),
    parseTextArgs: vi.fn((text: string) => ({
      subcommand: text.split(" ")[0] || undefined,
    })),
    // Shared helpers the adapters import. Real-ish stubs so adapter tests can
    // assert observable behavior (e.g. that the auth link/url is sent); the
    // exact production copy is asserted in the shared formatters/media tests.
    buildAuthLinkMessage: vi.fn(
      (url: string) => `Link your account to GAIA: ${url}`,
    ),
    htmlToPlainText: vi.fn((html: string) =>
      html
        .replaceAll(/<[^>]+>/g, "")
        .replaceAll(/&lt;/g, "<")
        .replaceAll(/&gt;/g, ">")
        .replaceAll(/&amp;/g, "&"),
    ),
    friendlyMediaError: vi.fn(
      (kind: string) => `Couldn't process that ${kind}.`,
    ),
    // Plain shared constant every adapter's download path imports — the real
    // value, so a test asserting the deadline asserts production's.
    MEDIA_READ_TIMEOUT_MS: 30_000,
    // The real outcome set, so an adapter's reaction result is production's value.
    REACTION_OUTCOME,
    unsupportedMediaMessage: vi.fn(
      (kind: string) => `I can't process ${kind} yet.`,
    ),
    // The REAL link-code helpers: a codeless message must pass through
    // untouched, and that is exactly what the adapter routing tests below
    // depend on — a stub would prove nothing about production.
    consumeInboundLinkCode: vi.fn(consumeInboundLinkCode),
    answerLinkOffer: vi.fn(answerLinkOffer),
    openLinkCode: vi.fn(openLinkCode),
    extractSubcommandArgs: vi.fn((name: string, raw?: string) =>
      name === "todo" || name === "workflow"
        ? { subcommand: (raw ?? "").trim().split(/\s+/)[0] || "list" }
        : {},
    ),
    // The real card helpers: pure functions that decide which buttons a native
    // renderer draws and how a tap's wire id reads, so card assertions are production's.
    ...cardInvoke,
    handleCardTap: vi.fn(),
    codeMarkdown,
    listMarkdown,
    quoteMarkdown,
    escapeHtml,
    escapeHtmlAttr,
    ...converters,
  };
}
