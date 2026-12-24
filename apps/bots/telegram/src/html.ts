import {
  type BotLogger,
  htmlToPlainText,
  sanitizeErrorForLog,
} from "@gaia/shared/bots";
import type { Message } from "@grammyjs/types";
import { GrammyError } from "grammy";

/**
 * True when Telegram rejected a message because of its HTML markup — a 400 whose
 * text mentions entity/tag parsing. Network, rate-limit (429), and server (5xx)
 * failures do not match, so the caller re-throws them instead of pointlessly
 * resending as plain text over a broken connection. grammY carries the Telegram
 * reason in `GrammyError.description`; other throwers put it in `message`.
 */
function isTelegramHtmlParseError(error: unknown): boolean {
  if (error instanceof GrammyError) {
    if (error.error_code !== 400) return false;
    return /can't parse|parse entities|start tag|end tag|entities/i.test(
      error.description,
    );
  }
  const message = error instanceof Error ? error.message : String(error);
  return /can't parse|parse entities|start tag|end tag|entities/i.test(message);
}

/**
 * Sends a message as Telegram HTML, falling back to stripped plain text if
 * Telegram ever rejects the markup (with fully escaped output this should not
 * happen). Returns the sent message so callers can capture its id.
 */
export async function sendHtml<Sent = Message.TextMessage>(
  send: (text: string, opts?: { parse_mode: "HTML" }) => Promise<Sent>,
  html: string,
  logger: BotLogger,
): Promise<Sent> {
  try {
    return await send(html, { parse_mode: "HTML" });
  } catch (error) {
    // Only recover from genuine HTML parse rejections. Network timeouts, 429
    // rate limits, and 5xx errors must re-throw so the normal retry/failure
    // path handles them instead of hammering a broken connection with a resend.
    if (!isTelegramHtmlParseError(error)) throw error;
    // Telegram rejected the HTML (usually an unbalanced entity). Recover by
    // sending plain text, but log it — silent fallback hides markdown bugs.
    logger.warn("telegram_html_parse_fallback", sanitizeErrorForLog(error));
    return await send(htmlToPlainText(html));
  }
}

/** True when an edit changed nothing: the message already shows it. */
export const isNotModified = (error: unknown): boolean =>
  error instanceof Error && error.message.includes("message is not modified");

/**
 * Edit a message as Telegram HTML, recovering from the one resend-fixable failure.
 * "message is not modified" is a no-op success; an HTML parse rejection retries as
 * stripped plain text (same gate as `sendHtml`); anything else is reported via
 * `onError` and rethrown — retrying on a 429/dead connection just burns another
 * call, and swallowing used to log stream success while the user saw stale text.
 */
export async function editHtml(
  edit: (text: string, opts?: { parse_mode: "HTML" }) => Promise<unknown>,
  html: string,
  onError: (err: unknown) => void,
  logger: BotLogger,
): Promise<void> {
  try {
    await edit(html, { parse_mode: "HTML" });
  } catch (e) {
    if (isNotModified(e)) return;
    if (!isTelegramHtmlParseError(e)) {
      onError(e);
      throw e;
    }
    logger.warn("telegram_html_parse_fallback", sanitizeErrorForLog(e));
    try {
      await edit(htmlToPlainText(html));
    } catch (err) {
      onError(err);
      throw err;
    }
  }
}
