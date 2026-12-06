import {
  type BotLogger,
  type OutboundFile,
  sanitizeErrorForLog,
} from "@gaia/shared/bots";
import { type Api, GrammyError, InputFile } from "grammy";
import { imageSize } from "image-size";

// sendPhoto's documented limits; an image past any of them goes as a document.
const TELEGRAM_PHOTO_MAX_BYTES = 10 * 1024 * 1024;
const TELEGRAM_PHOTO_MAX_DIMENSIONS_SUM_PX = 10_000;
const TELEGRAM_PHOTO_MAX_ASPECT_RATIO = 20;
// Telegram caps media captions (sendPhoto/sendDocument) at 1024 chars; an
// over-limit caption rejects the whole upload, so the file would never arrive.
const TELEGRAM_CAPTION_MAX_CHARS = 1024;

function telegramCaption(caption?: string): string | undefined {
  return caption ? caption.slice(0, TELEGRAM_CAPTION_MAX_CHARS) : undefined;
}

/** Whether sendPhoto accepts the image; Telegram keeps up to a 2560px copy, so a tall brief stays legible. */
function fitsTelegramPhoto(data: Buffer): boolean {
  if (data.length > TELEGRAM_PHOTO_MAX_BYTES) return false;
  const { width, height } = imageSize(data);
  return (
    width + height <= TELEGRAM_PHOTO_MAX_DIMENSIONS_SUM_PX &&
    Math.max(width, height) / Math.min(width, height) <=
      TELEGRAM_PHOTO_MAX_ASPECT_RATIO
  );
}

/**
 * Uploads an agent-generated file artifact to a Telegram chat as a photo
 * (for images) or a document.
 */
export async function sendTelegramFile(
  api: Api,
  destinationId: string,
  { data, mime, filename, caption }: OutboundFile,
): Promise<void> {
  const file = new InputFile(data, filename);
  const opts = { caption: telegramCaption(caption) };
  if (mime.startsWith("image/") && fitsTelegramPhoto(data)) {
    await api.sendPhoto(destinationId, file, opts);
  } else {
    await api.sendDocument(destinationId, file, opts);
  }
}

/**
 * Hands Telegram a photo's URL to fetch itself, so the bot neither downloads nor
 * uploads it; false when Telegram could not fetch it (a 400, e.g. localhost), which
 * then goes as bytes.
 */
export async function sendTelegramPhotoUrl(
  api: Api,
  destinationId: string,
  url: string,
  caption: string,
  logger: BotLogger,
): Promise<boolean> {
  try {
    await api.sendPhoto(destinationId, url, {
      caption: telegramCaption(caption),
    });
    return true;
  } catch (error) {
    if (!(error instanceof GrammyError && error.error_code === 400))
      throw error;
    logger.warn("telegram_photo_url_refused", sanitizeErrorForLog(error));
    return false;
  }
}
