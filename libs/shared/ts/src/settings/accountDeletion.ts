import { ApiError } from "../api/apiError";
import type {
  AccountDeletionStarted,
  AccountDeletionStatus,
  DeletionEnds,
} from "../api/generated";
import { formatDate } from "../utils/dateUtils";
import { settingsKeys } from "./queries";

/** The API's code for every request of an account that waits to be erased. */
export const ACCOUNT_BEING_DELETED = "ACCOUNT_BEING_DELETED";

/** The app's calls for deleting the account, and taking that back. */
export interface AccountDeletionApi {
  fetch: () => Promise<AccountDeletionStatus>;
  request: () => Promise<AccountDeletionStarted>;
  restore: () => Promise<unknown>;
}

/** Every word both apps show, so they never tell a person two different things. */
export const ACCOUNT_DELETION_COPY = {
  row: "Delete account",
  rowDetail: "Delete your account and everything in it",
  confirmTitle: "Delete your account?",
  confirm: "Delete account",
  cancel: "Cancel",
  requestFailed: "Couldn't delete your account. Nothing has changed.",
  lockedTitle: "Your account is being deleted",
  restore: "Restore account",
  restored: "Your account is back",
  restoreFailed: "Couldn't restore your account. Please try again.",
  signOut: "Sign out",
} as const;

const APPLE_NOTE =
  "Your Apple subscription keeps charging until you cancel it on your iPhone: Settings, your name, Subscriptions. We can't cancel it for you.";

const appleNote = (ends: DeletionEnds): string[] =>
  ends.apple_subscription ? [APPLE_NOTE] : [];

export const accountDeletionOptions = (
  api: Pick<AccountDeletionApi, "fetch">,
) => ({ queryKey: settingsKeys.accountDeletion, queryFn: api.fetch });

const longDate = (date: string, locale?: string): string =>
  formatDate(date, "long", { locale });

/** What deleting ends for this person, and what restoring does about it. */
function endedNow(
  { subscription, pro_until, apps }: DeletionEnds,
  locale?: string,
): string[] {
  const facts: string[] = [];
  if (pro_until)
    facts.push(
      `Your subscription won't renew. If you restore your account, you keep Pro until ${longDate(pro_until, locale)}.`,
    );
  else if (subscription)
    facts.push("Your subscription ends now. Restoring doesn't bring it back.");
  if (apps)
    facts.push(
      "Your apps are disconnected now. Restoring doesn't reconnect them.",
    );
  return facts;
}

/** What happens on deleting, one plain fact a line, before the person confirms. */
export function deletionFacts(
  { grace_days, ends }: Pick<AccountDeletionStatus, "grace_days" | "ends">,
  locale?: string,
): string[] {
  return [
    `Your account locks now. In ${grace_days} days, everything in it is erased for good.`,
    "Until then, you can sign in and restore it.",
    ...endedNow(ends, locale),
    ...appleNote(ends),
  ];
}

/** When a locked account is erased, and what restoring keeps. */
export const lockedAccountMessage = (
  eraseAfter: string,
  locale?: string,
): string =>
  `Everything in it will be erased on ${longDate(eraseAfter, locale)}. Restore it before then to keep your chats and schedules.`;

/** What restoring brings back, what it doesn't, and what Apple still charges for. */
export function restoreFacts(
  { ends }: Pick<AccountDeletionStatus, "ends">,
  locale?: string,
): string[] {
  const again = [
    ...(ends.subscription && !ends.pro_until ? ["subscribe again"] : []),
    ...(ends.apps ? ["reconnect your apps"] : []),
  ].join(" and ");
  const then = [
    ...(ends.pro_until
      ? [`have Pro until ${longDate(ends.pro_until, locale)}`]
      : []),
    ...(again ? [`need to ${again}`] : []),
  ].join(" and ");
  return [
    ...(then ? [`After restoring it, you'll ${then}.`] : []),
    ...appleNote(ends),
  ];
}

/** Whether a request was refused because the account waits to be erased. */
export const isAccountBeingDeleted = (error: unknown): boolean =>
  error instanceof ApiError && error.code === ACCOUNT_BEING_DELETED;
