import type { Analytics, AnalyticsId } from "../../analytics";
import { RETRY_POLICY } from "../../retry";
import type { GaiaClient } from "../api";
import type { OutboundAttachment } from "../consumer/envelope";
import type { PlatformName } from "../types";
import { retryTransientPlatformCall } from "../utils/delivery-errors";
import { BOT_FAILURE_REASON } from "../utils/failure-reasons";
import { renderForPlatform } from "../utils/formatters";
import {
  OUTBOUND_FILE_LIMITS,
  urlFilename,
  withMimeExtension,
} from "../utils/media";
import { wideLog } from "../utils/wide-events";

/** An outbound artifact, fetched and within the platform's cap, ready to upload. */
export interface OutboundFile {
  data: Buffer;
  /** The envelope's declared type, else what the server sent. */
  mime: string;
  filename: string;
  caption: string | undefined;
}

/** Runs one upload attempt, or wraps it in a retry. */
export type RunUpload = (upload: () => Promise<void>) => Promise<void>;

/** What delivering a file or photo needs from the adapter that sends it. */
export interface OutboundDeliveryDeps {
  platform: PlatformName;
  gaia: GaiaClient;
  analytics: Analytics;
  resolveDistinctId: (platformUserId: string) => Promise<AnalyticsId>;
  deliverOutbound: (
    destinationId: string,
    text: string,
    isChannel: boolean,
  ) => Promise<void>;
  sendOutboundFile: (
    destinationId: string,
    file: OutboundFile,
    isChannel: boolean,
  ) => Promise<void>;
  sendPhotoFromUrl: (
    destinationId: string,
    url: string,
    caption: string,
  ) => Promise<boolean>;
}

/**
 * Fetches a file artifact's bytes under the platform's size cap and uploads them
 * through sendOutboundFile, inside runUpload.
 */
export async function deliverOutboundFile(
  deps: OutboundDeliveryDeps,
  destinationId: string,
  attachment: OutboundAttachment,
  isChannel: boolean,
  runUpload: RunUpload,
): Promise<void> {
  const artifact = await fetchOutboundArtifact(
    deps,
    destinationId,
    attachment,
    isChannel,
  );
  if (!artifact) return; // too large — fetchOutboundArtifact already replied
  const mime = attachment.content_type ?? artifact.contentType;
  const file: OutboundFile = {
    data: artifact.data,
    mime,
    filename: withMimeExtension(attachment.filename, mime),
    caption: attachment.caption
      ? renderForPlatform(attachment.caption, deps.platform)
      : undefined,
  };
  await runUpload(() => deps.sendOutboundFile(destinationId, file, isChannel));
}

/**
 * Delivers a photo the API serves at `url`, such as a brief's edition:
 * by URL where the platform fetches it itself, else downloaded and uploaded. Its
 * caption is rendered for the platform the way a message's text is.
 */
export async function deliverPhoto(
  deps: OutboundDeliveryDeps,
  destinationId: string,
  url: string,
  caption: string,
  isChannel: boolean,
): Promise<void> {
  const sent = await retryTransientPlatformCall(() =>
    deps.sendPhotoFromUrl(
      destinationId,
      url,
      renderForPlatform(caption, deps.platform),
    ),
  );
  if (sent) return;
  await deliverOutboundFile(
    deps,
    destinationId,
    { url, filename: urlFilename(url), content_type: null, caption },
    isChannel,
    retryTransientPlatformCall,
  );
}

/** Downloads an outbound artifact from GAIA, or from its URL, retrying transient failures. */
export function downloadOutboundArtifact(
  { gaia, platform }: OutboundDeliveryDeps,
  destinationId: string,
  attachment: OutboundAttachment,
): Promise<{ data: Buffer; contentType: string }> {
  const ctx = { platform, platformUserId: destinationId };
  return retryTransientPlatformCall(
    () =>
      attachment.url != null
        ? gaia.downloadAttachmentUrl(attachment.url, ctx)
        : gaia.downloadArtifact(
            attachment.conversation_id,
            attachment.path,
            ctx,
          ),
    RETRY_POLICY.OWN_API,
  );
}

/**
 * Fetches an outbound artifact's bytes, enforcing this platform's file-size
 * cap. Returns the bytes, or `null` after sending a short "too large" note via
 * deliverOutbound when the artifact exceeds the limit — so an oversized file
 * tells the user instead of silently dead-lettering on a rejected upload.
 */
async function fetchOutboundArtifact(
  deps: OutboundDeliveryDeps,
  destinationId: string,
  attachment: OutboundAttachment,
  isChannel: boolean,
): Promise<{ data: Buffer; contentType: string } | null> {
  const { platform } = deps;
  const artifact = await downloadOutboundArtifact(
    deps,
    destinationId,
    attachment,
  );
  const limit = OUTBOUND_FILE_LIMITS[platform];
  if (artifact.data.length > limit) {
    // `platform` is already on every line's envelope — repeating it as a
    // field collides with the reserved key and lands as `ctx_platform`.
    wideLog.warning("outbound_file_too_large", {
      attachment_filename: attachment.filename,
      bytes: artifact.data.length,
      limit,
    });
    wideLog.fail(BOT_FAILURE_REASON.FILE_TOO_LARGE);
    // A generated artifact the user never receives. Captured, not just
    // logged: this is a product failure with a per-platform size cause, and
    // its rate is the signal for raising a limit or chunking the output.
    deps.analytics.capture(
      await deps.resolveDistinctId(destinationId),
      "bot:file_delivered",
      {
        success: false,
        reason: "too_large",
        bytes: artifact.data.length,
        limit,
      },
    );
    await deps.deliverOutbound(
      destinationId,
      renderForPlatform(
        `I generated *${attachment.filename}*, but it's too large to send on ${platform} (max ${Math.floor(limit / (1024 * 1024))} MB).`,
        platform,
      ),
      isChannel,
    );
    return null;
  }
  return artifact;
}
