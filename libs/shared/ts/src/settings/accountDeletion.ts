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

/** What deleting ends for this person for good; null when that is nothing. */
function lostOnDeleting({ subscription, apps }: DeletionEnds): string | null {
  if (subscription && apps)
    return "Your subscription ends now, even if you've paid for more days. Your apps are disconnected too. Restoring doesn't bring these back.";
  if (subscription)
    return "Your subscription ends now, even if you've paid for more days. Restoring doesn't bring it back.";
  if (apps)
    return "Your apps are disconnected now. Restoring doesn't reconnect them.";
  return null;
}

/** What happens on deleting, one plain fact a line, before the person confirms. */
export function deletionFacts({
  grace_days,
  ends,
}: Pick<AccountDeletionStatus, "grace_days" | "ends">): string[] {
  const lost = lostOnDeleting(ends);
  return [
    `Your account locks now. In ${grace_days} days, everything in it is erased for good.`,
    "Until then, you can sign in and restore it.",
    ...(lost ? [lost] : []),
    ...appleNote(ends),
  ];
}

/** When a locked account is erased, and what restoring keeps. */
export const lockedAccountMessage = (
  eraseAfter: string,
  locale?: string,
): string =>
  `Everything in it will be erased on ${formatDate(eraseAfter, "long", { locale })}. Restore it before then to keep your chats and schedules.`;

/** What this person has to set up again after restoring, and what Apple still charges for. */
export function restoreFacts({
  ends,
}: Pick<AccountDeletionStatus, "ends">): string[] {
  const again = [
    ...(ends.subscription ? ["subscribe again"] : []),
    ...(ends.apps ? ["reconnect your apps"] : []),
  ];
  return [
    ...(again.length > 0
      ? [`After restoring it, you'll need to ${again.join(" and ")}.`]
      : []),
    ...appleNote(ends),
  ];
}

/** Whether a request was refused because the account waits to be erased. */
export const isAccountBeingDeleted = (error: unknown): boolean =>
  error instanceof ApiError && error.code === ACCOUNT_BEING_DELETED;
