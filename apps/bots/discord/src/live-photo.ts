import type { LivePhotoFrame, LivePhotos } from "@gaia/shared/bots";
import type { Client } from "discord.js";

/** Uploaded, not linked: an embed of a dev or self-hosted API's URL would not load. */
async function photoMessage(frame: LivePhotoFrame) {
  const { data, filename } = await frame.download();
  return {
    content: frame.caption,
    files: [{ attachment: data, name: filename }],
  };
}

/** A photo message in a user's DM whose image is replaced by an edit. */
export function discordLivePhotos(client: () => Client): LivePhotos {
  return {
    post: async (platformUserId, first) => {
      const user = await client().users.fetch(platformUserId);
      const message = await user.send(await photoMessage(first));
      return {
        replace: async (next) => {
          // discord.js names only the new file on an edit that uploads one, so the old image goes.
          await message.edit(await photoMessage(next));
        },
      };
    },
  };
}
