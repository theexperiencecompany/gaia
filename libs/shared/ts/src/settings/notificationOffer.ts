const MOST_OFFERS = 2;
const OFFER_AGAIN_AFTER_MS = 7 * 24 * 60 * 60 * 1000;

/** What one person was asked about notifications on one phone, in onboarding or in a chat. */
export interface NotificationOffers {
  offers: number;
  /** When they were last asked, as an ISO time; null when they never were. */
  offeredAt: string | null;
}

export const NEVER_OFFERED: NotificationOffers = { offers: 0, offeredAt: null };

/** They said "Not now", or closed the offer: they may be asked once more, a week on. */
export const offeredOnce = (
  { offers }: NotificationOffers,
  now: Date,
): NotificationOffers => ({
  offers: offers + 1,
  offeredAt: now.toISOString(),
});

/** They said yes: GAIA never asks again, whatever they then answer the system. */
export const offerAccepted = (now: Date): NotificationOffers => ({
  offers: MOST_OFFERS,
  offeredAt: now.toISOString(),
});

/** Whether GAIA may offer notifications: twice at most, a week apart. */
export const mayOffer = (
  { offers, offeredAt }: NotificationOffers,
  now: Date,
): boolean =>
  offers < MOST_OFFERS &&
  (offeredAt === null ||
    now.getTime() - Date.parse(offeredAt) >= OFFER_AGAIN_AFTER_MS);
