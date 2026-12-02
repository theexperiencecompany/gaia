import {
  fetchBytesCapped,
  type IncomingMedia,
  MEDIA_READ_TIMEOUT_MS,
  type MediaKind,
} from "@gaia/shared/bots";
import type { Message } from "@grammyjs/types";
import type { Api } from "grammy";
import { hasTelegramMention, stripTelegramMention } from "./mention";

/** A Telegram media payload normalised for the shared media pipeline. */
export interface TelegramMedia {
  kind: MediaKind;
  isVoiceNote: boolean;
  mimeType: string;
  filename?: string;
  /** Telegram file_id, resolved to a download URL via getFile. */
  fileId: string;
  /** Size Telegram declares for the file, when it reports one. */
  sizeBytes?: number;
}

/**
 * Map a grammY {@link Message} onto a {@link TelegramMedia} descriptor, or null
 * when no recognised media is present. Exported pure for unit-testing without a
 * live grammY context. Photos arrive ascending-size (last = highest resolution);
 * voice notes are flagged separately from audio; video/video-notes/animations/
 * stickers map to kinds the shared pipeline rejects without downloading.
 */
export function extractTelegramMedia(msg: Message): TelegramMedia | null {
  if (msg.photo && msg.photo.length > 0) {
    const largest = msg.photo[msg.photo.length - 1];
    return {
      kind: "image",
      isVoiceNote: false,
      mimeType: "image/jpeg",
      fileId: largest.file_id,
      sizeBytes: largest.file_size,
    };
  }
  if (msg.voice) {
    return {
      kind: "audio",
      isVoiceNote: true,
      mimeType: msg.voice.mime_type ?? "audio/ogg",
      fileId: msg.voice.file_id,
      sizeBytes: msg.voice.file_size,
    };
  }
  if (msg.audio) {
    return {
      kind: "audio",
      isVoiceNote: false,
      mimeType: msg.audio.mime_type ?? "audio/mpeg",
      filename: msg.audio.file_name,
      fileId: msg.audio.file_id,
      sizeBytes: msg.audio.file_size,
    };
  }
  if (msg.document) {
    return {
      kind: "document",
      isVoiceNote: false,
      mimeType: msg.document.mime_type ?? "application/octet-stream",
      filename: msg.document.file_name,
      fileId: msg.document.file_id,
      sizeBytes: msg.document.file_size,
    };
  }
  const video = msg.video ?? msg.video_note ?? msg.animation;
  if (video) {
    return {
      kind: "video",
      isVoiceNote: false,
      mimeType: "video/mp4",
      fileId: video.file_id,
      sizeBytes: video.file_size,
    };
  }
  if (msg.sticker) {
    return {
      kind: "sticker",
      isVoiceNote: false,
      mimeType: "image/webp",
      fileId: msg.sticker.file_id,
      sizeBytes: msg.sticker.file_size,
    };
  }
  return null;
}

/**
 * The media a message carries, ready for the shared media pipeline, or null when it
 * carries none or is not for the bot: a group needs a caption @mention, like text.
 */
export function telegramIncomingMedia(
  msg: Message,
  isPrivate: boolean,
  botUsername: string | undefined,
): { media: IncomingMedia; fileId: string } | null {
  const extracted = extractTelegramMedia(msg);
  if (!extracted) return null;

  let caption = msg.caption?.trim() || undefined;

  if (!isPrivate) {
    // Group: only engage when the caption @mentions the bot, like text.
    if (!botUsername || !caption) return null;
    if (!hasTelegramMention(caption, botUsername)) return null;
    caption = stripTelegramMention(caption, botUsername) || undefined;
  }

  return {
    media: {
      kind: extracted.kind,
      isVoiceNote: extracted.isVoiceNote,
      mimeType: extracted.mimeType,
      filename: extracted.filename,
      sizeBytes: extracted.sizeBytes,
      caption,
    },
    fileId: extracted.fileId,
  };
}

/**
 * Downloads a Telegram file by id, reading at most `maxBytes`. `getFile`
 * returns a path under the Bot API file endpoint; we stream the raw bytes
 * from there and stop at the cap, so an oversize file is never buffered
 * whole. Telegram caps Bot API downloads at 20 MB — larger files throw and
 * surface as a friendly error.
 */
export async function downloadTelegramFile(
  api: Api,
  token: string,
  fileId: string,
  maxBytes: number,
): Promise<Uint8Array> {
  const file = await api.getFile(fileId);
  if (!file.file_path) {
    throw new Error("Telegram getFile returned no file_path");
  }
  const url = `https://api.telegram.org/file/bot${token}/${file.file_path}`;
  return fetchBytesCapped(
    url,
    maxBytes,
    "Telegram file",
    MEDIA_READ_TIMEOUT_MS,
  );
}
