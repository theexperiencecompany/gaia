import type { Client, SendableChannels, User } from "discord.js";

/**
 * Where an outbound message is sent: the channel itself for a group/channel
 * conversation, else the user, whose send is their DM.
 */
export async function outboundTarget(
  client: Client,
  destinationId: string,
  isChannel: boolean,
): Promise<SendableChannels | User> {
  if (!isChannel) return client.users.fetch(destinationId);
  const channel = await client.channels.fetch(destinationId);
  if (channel?.isTextBased() && "send" in channel) return channel;
  throw new Error(
    `Discord destination ${destinationId} is not a sendable text channel`,
  );
}
