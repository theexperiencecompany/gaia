/** Returns true if the message text contains a @botUsername mention. */
export function hasTelegramMention(text: string, botUsername: string): boolean {
  return text.includes(`@${botUsername}`);
}

/** Removes all @botUsername mentions from text and trims whitespace. */
export function stripTelegramMention(
  text: string,
  botUsername: string,
): string {
  return text.replaceAll(`@${botUsername}`, "").trim();
}
