/** A photo message in a user's DM that later frames replace in place: a browser run's steps. */

import type { SentPhoto } from "../conversation/follower.types";
import { retryTransientPlatformCall } from "../utils/delivery-errors";
import { renderForPlatform } from "../utils/formatters";
import { urlFilename, withMimeExtension } from "../utils/media";
import {
  downloadOutboundArtifact,
  type OutboundDeliveryDeps,
  type OutboundFile,
} from "./outbound-delivery";

/** One frame of a live photo: its image by URL, or as bytes for a platform that uploads it. */
export interface LivePhotoFrame {
  url: string;
  /** Already rendered for the platform. */
  caption: string;
  download: () => Promise<OutboundFile>;
}

/** A photo message a platform can swap another frame into. */
export interface PlatformPhoto {
  replace: (frame: LivePhotoFrame) => Promise<void>;
}

/** Set by a platform that can edit a photo message: posts one to a user's DM. */
export interface LivePhotos {
  post: (
    platformUserId: string,
    frame: LivePhotoFrame,
  ) => Promise<PlatformPhoto>;
}

/**
 * Posts a photo to a user's DM that later frames replace in place. A post is retried like
 * any send; a replacement is not, since the next frame supersedes it.
 */
export async function postLivePhoto(
  deps: OutboundDeliveryDeps,
  livePhotos: LivePhotos,
  platformUserId: string,
  url: string,
  caption: string,
): Promise<SentPhoto> {
  const frame = (frameUrl: string, text: string): LivePhotoFrame => {
    const rendered = renderForPlatform(text, deps.platform);
    return {
      url: frameUrl,
      caption: rendered,
      download: async () => {
        const { data, contentType } = await downloadOutboundArtifact(
          deps,
          platformUserId,
          { url: frameUrl, filename: urlFilename(frameUrl) },
        );
        return {
          data,
          mime: contentType,
          filename: withMimeExtension(urlFilename(frameUrl), contentType),
          caption: rendered,
        };
      },
    };
  };
  const first = frame(url, caption);
  const photo = await retryTransientPlatformCall(() =>
    livePhotos.post(platformUserId, first),
  );
  return { replace: (next, text) => photo.replace(frame(next, text)) };
}
