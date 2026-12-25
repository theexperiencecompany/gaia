/**
 * Bot utility barrel export.
 *
 * Two layers of reusable logic, ordered from low-level to high-level:
 *
 * 1. formatters - Pure functions that turn data into display strings.
 *    Use these when you need custom response assembly.
 *
 * 2. commands  - Business-logic handlers that call GaiaClient, format results,
 *    and return a ready-to-send string. Bot adapters call these directly.
 *
 * Text helpers (arg parsing, platform limits, truncation, chunking) live in
 * ./text so sibling modules can import them without a barrel import cycle.
 */

export {
  initialDeliveryState,
  LIVE_PREVIEW_SHARE,
  stepDelivery,
} from "./bubble-delivery";
export type {
  DeliveryConfig,
  DeliveryEvent,
  DeliveryOp,
  DeliveryState,
  MessageSlot,
} from "./bubble-delivery.types";
export { BUBBLE_PAUSE_MS } from "./bubbles";
export {
  dispatchTodoSubcommand,
  dispatchWorkflowSubcommand,
  handleConversationList,
  handleNewConversation,
  handleTodoComplete,
  handleTodoCreate,
  handleTodoDelete,
  handleTodoList,
  handleWorkflowCreate,
  handleWorkflowDelete,
  handleWorkflowExecute,
  handleWorkflowGet,
  handleWorkflowList,
} from "./commands";
export { sendChunked } from "./delivery";
export {
  isMessageGoneError,
  retryTransientPlatformCall,
} from "./delivery-errors";
export type { BotFailureReason } from "./failure-reasons";
export {
  BOT_FAILURE_REASON,
  classifyBotFailure,
  recordBotFailure,
} from "./failure-reasons";
export { fetchBytesCapped, readResponseBytesCapped } from "./fetch-bytes";
export {
  buildAuthLinkMessage,
  buildPlanRequiredMessage,
  COMMAND_HELP,
  convertToDiscordMarkdown,
  convertToImessageText,
  convertToSlackMrkdwn,
  convertToTelegramHtml,
  convertToWhatsAppMarkdown,
  escapeHtml,
  escapeHtmlAttr,
  formatBotError,
  formatConversation,
  formatConversationList,
  formatTodo,
  formatTodoList,
  formatWorkflow,
  formatWorkflowList,
  htmlToPlainText,
  PLATFORM_MARKDOWN,
  renderForPlatform,
  slackMention,
} from "./formatters";
export type { BotLogFields, BotLogger, BotLogLevel } from "./logger";
export {
  createBotLogger,
  emitBotLogLine,
  getHttpStatus,
  hashLogIdentifier,
  sanitizeErrorForLog,
} from "./logger";
export {
  BOT_MAX_FILES_PER_MESSAGE,
  BOT_MEDIA_LIMITS,
  extensionForMime,
  friendlyMediaError,
  MEDIA_READ_TIMEOUT_MS,
  MediaReadTimeoutError,
  mediaKindFromMime,
  OUTBOUND_FILE_LIMITS,
  processBotMedia,
  unfetchableMediaMessage,
  unsupportedMediaMessage,
} from "./media";
export type {
  IncomingAttachment,
  IncomingMedia,
  MediaBatchOutcome,
  MediaKind,
  MediaOutcome,
} from "./media.types";
export type { ReactionOutcome } from "./reaction-outcome";
export { REACTION_OUTCOME } from "./reaction-outcome";
export {
  BODY_READ_TIMEOUT,
  BODY_TOO_LARGE,
  readBodyBytesBounded,
  WEBHOOK_BODY_READ_TIMEOUT_MS,
  WEBHOOK_MAX_BODY_BYTES,
} from "./request-body";
export { readStreamBytesCapped } from "./stream-bytes";
export {
  chunkResponse,
  extractSubcommandArgs,
  isTableRow,
  isTableSeparator,
  PLATFORM_LIMITS,
  parseTextArgs,
} from "./text";
export { withTimeout } from "./timeout";
export type {
  BotWideEventFields,
  WideEventBoundaryFields,
  WideEventEntry,
} from "./wide-events";
export { WIDE_EVENT_MESSAGE, wideLog, withWideEvent } from "./wide-events";
