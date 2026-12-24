/** What the app and the person are doing right now. */
export interface ReloadMoment {
  /** React Native's word for it; inactive is under a system sheet or the app switcher. */
  appState: string;
  /** Nothing was touched since the app was opened or came back. */
  isUntouched: boolean;
  /** On the screen a reload lands on: the chats, or the sign-in screen. */
  isAtStart: boolean;
  hasOpenChat: boolean;
  /** The saved sign-in is still being read or renewed. */
  isRestoring: boolean;
  isSigningIn: boolean;
  /** Something on the message being written that a reload would lose; an upload is one of its files. */
  hasUnsavedDraft: boolean;
  /** A message is being delivered or its answer is coming in. */
  isReplying: boolean;
  /** An open sheet, a picker, a filled-in field, a change on its way to the server: whatever took a hold. */
  isHeld: boolean;
}

/**
 * Whether reloading now would cost the person nothing.
 * Never while something would be lost; otherwise once they left, or before they did anything.
 */
export function mayReload(moment: ReloadMoment): boolean {
  if (
    !moment.isAtStart ||
    moment.isRestoring ||
    moment.isSigningIn ||
    moment.hasUnsavedDraft ||
    moment.isReplying ||
    moment.isHeld
  )
    return false;
  if (moment.appState === "background") return true;
  return (
    moment.appState === "active" && moment.isUntouched && !moment.hasOpenChat
  );
}
