import type { ChatChannelOrder } from "../api/generated";
import { NOTIFICATION_CHANNEL_LABELS } from "../constants/channels";

const MOST_OFFERS = 2;
const OFFER_AGAIN_AFTER_MS = 7 * 24 * 60 * 60 * 1000;

/** What one person was asked about notifications on one phone, in onboarding or as the app opened. */
export interface NotificationOffers {
  offers: number;
  /** When they were last asked, as an ISO time; null when they never were. */
  offeredAt: string | null;
}

export const NEVER_OFFERED: NotificationOffers = { offers: 0, offeredAt: null };

/** What the phone remembers of one person: what they were asked, and whether they turned this phone off by hand. */
interface OfferState extends NotificationOffers {
  isOff: boolean;
}

/** What the phone's system allows: undecided until its own prompt was answered, which it shows once. */
export type PushPermission = "undecided" | "granted" | "denied";

/** Tell someone that a yes moves their messages; null when it moves none. */
const movesHereLine = ({ phone_replaces }: ChatChannelOrder): string | null =>
  phone_replaces
    ? `I'll message you here instead of ${NOTIFICATION_CHANNEL_LABELS[phone_replaces]}.`
    : null;

export interface NotificationOfferPorts {
  currentUserId: () => string | undefined;
  readPermission: () => Promise<PushPermission>;
  readState: (userId: string) => Promise<OfferState>;
  updateState: (
    userId: string,
    change: (state: OfferState) => NotificationOffers,
  ) => Promise<void>;
  /** Show the system's own prompt, and register the phone if they agree. */
  askSystem: () => Promise<PushPermission>;
  readOrder: () => Promise<ChatChannelOrder>;
  /** Show the question; movesHere says which chat app a yes takes over from, when it does. */
  showOffer: (movesHere: string | null) => void;
}

/** They said "Not now", or closed the offer: they may be asked once more, a week on. */
const offeredOnce = ({ offers }: NotificationOffers): NotificationOffers => ({
  offers: offers + 1,
  offeredAt: new Date().toISOString(),
});

/** They said yes: GAIA never asks again, whatever they then answer the system. */
const offerAccepted = (): NotificationOffers => ({
  offers: MOST_OFFERS,
  offeredAt: new Date().toISOString(),
});

/** Whether GAIA may offer notifications: twice at most, a week apart. */
const mayOffer = ({ offers, offeredAt }: NotificationOffers): boolean =>
  offers < MOST_OFFERS &&
  (offeredAt === null ||
    Date.now() - Date.parse(offeredAt) >= OFFER_AGAIN_AFTER_MS);

/** Asking for notifications: one record per person, which onboarding and the app's opening both read and write. */
export function createNotificationOffer(ports: NotificationOfferPorts) {
  const record = async (
    change: (state: NotificationOffers) => NotificationOffers,
  ): Promise<void> => {
    const userId = ports.currentUserId();
    if (userId) await ports.updateState(userId, change);
  };

  /** Whether the system would still show its own prompt. */
  const canOffer = async (): Promise<boolean> =>
    (await ports.readPermission()) === "undecided";

  /** What a yes changes for this person, to say beside the question; null when nothing moves. */
  const movesHere = async (): Promise<string | null> =>
    movesHereLine(await ports.readOrder());

  /** They said yes: show the system's prompt, and never offer again. */
  const accept = async (): Promise<"granted" | "denied" | "unavailable"> => {
    await record(offerAccepted);
    const permission = await ports.readPermission();
    if (permission === "granted") return "granted";
    if (permission === "denied") return "unavailable";
    return (await ports.askSystem()) === "granted" ? "granted" : "denied";
  };

  /** They said "Not now" in onboarding: the app may ask once more, a week from now at the earliest. */
  const decline = (): Promise<void> => record(offeredOnce);

  /** Offer notifications to someone at their chat, unless it is settled or too soon. */
  const offerOnOpen = async (): Promise<void> => {
    const userId = ports.currentUserId();
    if (!userId || !(await canOffer())) return;
    const state = await ports.readState(userId);
    if (state.isOff || !mayOffer(state)) return;
    // Read before it counts: offline a yes could not reach the server, so the next opening asks.
    const line = await movesHere();
    // Counted before it is shown: closing it, or the app, is a "Not now" too.
    await ports.updateState(userId, offeredOnce);
    if (ports.currentUserId() === userId) ports.showOffer(line);
  };

  return { canOffer, movesHere, accept, decline, offerOnOpen };
}
