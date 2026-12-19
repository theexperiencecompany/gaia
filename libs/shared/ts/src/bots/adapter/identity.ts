import {
  type Analytics,
  type AnalyticsContext,
  type AnalyticsId,
  type BotEventName,
  type EventProperties,
  parseUserId,
  platformIdentity,
} from "../../analytics";
import type { GaiaClient } from "../api";
import type { LinkState } from "../link-codes.types";
import type { AuthStatus, PlatformName } from "../types";
import { type BotLogger, hashLogIdentifier } from "../utils/logger";
import { withTimeout } from "../utils/timeout";

/**
 * Ceiling on the link-status check that runs ahead of a user's message (welcome gate, one-tap
 * code). Past it the message goes on as if the check failed, rather than waiting on the API.
 */
const LINK_STATE_CHECK_TIMEOUT_MS = 2_000;

/** What resolving a platform user's identity needs from the adapter, read at call time. */
export interface IdentityDeps {
  platform: PlatformName;
  gaia: GaiaClient;
  analytics: Analytics;
  logger: BotLogger;
}

/**
 * Who a platform user is to GAIA: their PostHog distinct_id, whether they are linked, and
 * whether they are owed the first-contact welcome. Holds the per-process caches for all three.
 */
export class UserIdentities {
  /**
   * Resolved PostHog distinct_id per platform user, for the life of the process.
   *
   * A cache, not a source of truth: the link state lives in Postgres behind
   * `checkAuthStatus`. It exists because the id is needed on every event and an
   * HTTP round trip per capture would put the analytics path in the latency
   * budget of every message.
   */
  private readonly distinctIdCache = new Map<string, AnalyticsId>();
  /** Unlinked users greeted this process, deduped so the welcome does not repeat on every message. */
  private readonly welcomedUsers = new Set<string>();
  /**
   * Users last seen linked this process, so the welcome gate on every message costs a known-linked
   * user no round-trip. Only the welcome gate reads it: {@link linkState} always asks, and keeps
   * this in step with the answer, so a user who unlinked and comes back with a one-tap code is
   * seen as unlinked and their code redeemed.
   */
  private readonly linkedUsers = new Set<string>();

  /** deps is read on every call: the adapter's client and analytics are set at boot. */
  constructor(private readonly deps: () => IdentityDeps) {}

  /**
   * The PostHog distinct_id for a platform user: their stable GAIA user id once linked,
   * otherwise `"<platform>:<platformUserId>"`. Keying on the GAIA id joins bot activity to the
   * same profile as web/API (the backend attributes `bot.py::chat` the same way); an alias
   * later folds an unlinked user's history in. A failed lookup degrades to the platform id
   * (recoverable) rather than dropping the event.
   */
  async resolveDistinctId(platformUserId: string): Promise<AnalyticsId> {
    const cached = this.distinctIdCache.get(platformUserId);
    if (cached) return cached;

    const { platform, logger } = this.deps();
    const platformDistinctId = platformIdentity(platform, platformUserId);
    let status: AuthStatus;
    try {
      status = await this.checkAuthStatusBounded(platformUserId);
    } catch (error) {
      logger.error(
        "analytics_identity_resolve_failed",
        { user_hash: hashLogIdentifier(platformUserId) },
        error,
      );
      return platformDistinctId;
    }
    return (
      this.recordLinkedIdentity(platformUserId, status) ?? platformDistinctId
    );
  }

  /** Captures an event once the user's identity resolves, so the lookup never holds the message. */
  captureOnceResolved<E extends BotEventName>(
    analytics: Promise<AnalyticsContext>,
    event: E,
    properties: EventProperties[E],
  ): void {
    void analytics.then(
      ({ client, distinctId }) => client.capture(distinctId, event, properties),
      (error: unknown) =>
        this.deps().logger.error("analytics_capture_dropped", { event }, error),
    );
  }

  /**
   * Whether a platform user is linked to a GAIA account, asked fresh each time. The check sits
   * ahead of the user's message, so it is bounded: a failed or slow check is `unknown`, not
   * `unlinked`, and callers pick their own safe default from that.
   */
  async linkState(userId: string): Promise<LinkState> {
    try {
      const status = await this.checkAuthStatusBounded(userId);
      this.recordLinkedIdentity(userId, status);
      if (!status.authenticated) {
        this.linkedUsers.delete(userId);
        return "unlinked";
      }
      this.linkedUsers.add(userId);
      return "linked";
    } catch (error) {
      this.deps().logger.error(
        "welcome_auth_check_failed",
        { user_hash: hashLogIdentifier(userId) },
        error,
      );
      return "unknown";
    }
  }

  /**
   * Welcome gate shared by adapters that greet a user on first contact (Discord DM embed,
   * WhatsApp and iMessage text). Greets ONLY while the GAIA account is unlinked — driven by the
   * persistent auth status (Postgres), not process memory, which fixes a bug where a restart
   * re-greeted already-linked users. For an unlinked user it still fires at most once per
   * process; a failed check greets no one.
   */
  async shouldSendWelcome(userId: string): Promise<boolean> {
    if (this.welcomedUsers.has(userId) || this.linkedUsers.has(userId)) {
      return false;
    }
    // Mark in-flight before the await so two concurrent first messages can't
    // both pass the check and send duplicate welcomes. Cleared again whenever
    // the user turns out to be linked or the check fails.
    this.welcomedUsers.add(userId);
    if ((await this.linkState(userId)) === "unlinked") return true;
    this.welcomedUsers.delete(userId);
    return false;
  }

  /** The user's auth status, bounded: every caller sits on a user's message path. */
  private checkAuthStatusBounded(platformUserId: string): Promise<AuthStatus> {
    const { gaia, platform } = this.deps();
    return withTimeout(
      gaia.checkAuthStatus(platform, platformUserId),
      LINK_STATE_CHECK_TIMEOUT_MS,
      "auth_check_timeout",
    );
  }

  /**
   * Caches a linked user's GAIA id from any auth-status answer, aliasing the pre-link platform
   * id onto it the first time this process sees them linked. Null while unlinked.
   */
  private recordLinkedIdentity(
    platformUserId: string,
    status: AuthStatus,
  ): AnalyticsId | null {
    if (!status.user_id) return null;
    const cached = this.distinctIdCache.get(platformUserId);
    if (cached) return cached;
    const { analytics, platform } = this.deps();
    const userId = parseUserId(status.user_id);
    analytics.alias(platformIdentity(platform, platformUserId), userId);
    this.distinctIdCache.set(platformUserId, userId);
    return userId;
  }
}
