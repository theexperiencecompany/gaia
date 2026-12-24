/**
 * Bot adapter layer.
 *
 * Provides the {@link BaseBotAdapter} abstract class that all platform bots
 * extend.
 *
 * @module
 */
export { BaseBotAdapter } from "./base";
export { BotServer } from "./base-server";
export type { LivePhotoFrame, LivePhotos } from "./live-photo";
export type { OutboundFile } from "./outbound-delivery";
export { runBotProcess } from "./process-lifecycle";
