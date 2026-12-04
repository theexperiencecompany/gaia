/**
 * Telegram native card delivery (Bot API 10.4 widgets in private chats, rich
 * messages, and plain HTML fallback) and widget tap handling.
 *
 * @module
 */
import {
  type BotLogger,
  CARD_REPLY_PROMPTS,
  type Card,
  chunkResponse,
  decodeCardActionData,
  decodeCardReplyData,
  type GaiaClient,
  handleCardTap,
  type PlatformName,
  renderCardText,
  renderForPlatform,
  sanitizeErrorForLog,
} from "@gaia/shared/bots";
import { type Bot, GrammyError } from "grammy";
import type { Message } from "grammy/types";
import { renderTelegramCard } from "./card";
import {
  renderCardWidget,
  widgetAnswer,
  widgetState,
} from "./widgets/card-widget";
import { type WidgetQuery, widgetApi } from "./widgets/widget-api";

export interface TelegramCardContext {
  bot: Bot;
  gaia: GaiaClient;
  platform: PlatformName;
  logger: BotLogger;
  sendHtmlText: (
    chatId: number | string,
    html: string,
  ) => Promise<Pick<Message, "message_id">>;
}

/**
 * Handles a button tapped inside a card widget, answering within Telegram's
 * 15 s window. A reply button asks its question in chat, as the inline button
 * does. An invoke button runs through the shared card-action path; once it
 * lands, the settled badge is written into the widget's chat state, so the
 * widget redraws on `chatDataChanged` and after a restart.
 */
export async function handleTelegramWidgetTap(
  ctx: TelegramCardContext,
  query: WidgetQuery,
): Promise<void> {
  const widgets = widgetApi(ctx.bot.api);
  const prompt = decodeCardReplyData(query.data);
  if (prompt) {
    await widgets.answerWidgetQuery({ widget_query_id: query.id });
    if (query.chat) {
      await ctx.bot.api.sendMessage(query.chat.id, CARD_REPLY_PROMPTS[prompt], {
        reply_markup: { force_reply: true },
      });
    }
    return;
  }
  const actionId = decodeCardActionData(query.data);
  if (!actionId) {
    // Not ours: answer anyway, or the widget waits out its TIMEOUT.
    await widgets.answerWidgetQuery({ widget_query_id: query.id });
    return;
  }
  await handleCardTap({
    gaia: ctx.gaia,
    user: {
      platform: ctx.platform,
      platformUserId: query.from.id.toString(),
    },
    actionId,
    show: async (result) => {
      const settled = result.outcome === "done" ? result.card : null;
      await widgets.answerWidgetQuery({
        widget_query_id: query.id,
        data: widgetAnswer(result.message, settled),
      });
      const state = widgetState(settled);
      if (!state || !query.chat || query.message_id === undefined) return;
      await widgets.editMessageWidgetData({
        chat_id: query.chat.id,
        message_id: query.message_id,
        chat_data: state,
      });
    },
  });
}

/**
 * Sends a card to a chat. In a private chat (widgets work only there in
 * production) a card the widget can draw goes out as a GAIA-themed widget;
 * everything else, and a widget Telegram refuses (a 400), as a rich message.
 * Anything else (network, rate limit) re-throws to the normal failure path.
 */
export async function deliverTelegramCard(
  ctx: TelegramCardContext,
  chatId: number | string,
  card: Card,
  privateChat: boolean,
): Promise<Pick<Message, "message_id">> {
  const widget = privateChat ? renderCardWidget(card) : null;
  if (!widget) return sendTelegramRichCard(ctx, chatId, card);
  try {
    return await widgetApi(ctx.bot.api).sendWidget({
      chat_id: chatId,
      ...widget,
      allow_queries: true,
    });
  } catch (error) {
    if (!(error instanceof GrammyError) || error.error_code !== 400)
      throw error;
    ctx.logger.warn("widget_send_failed", sanitizeErrorForLog(error));
    return sendTelegramRichCard(ctx, chatId, card);
  }
}

/**
 * Sends a card as a rich message. Telegram refusing the content (a 400) falls
 * back to the card's text, so the user still gets it; anything else (network,
 * rate limit) re-throws to the normal failure path.
 */
async function sendTelegramRichCard(
  ctx: TelegramCardContext,
  chatId: number | string,
  card: Card,
): Promise<Pick<Message, "message_id">> {
  try {
    return await ctx.bot.api.sendRichMessage(chatId, renderTelegramCard(card));
  } catch (error) {
    if (!(error instanceof GrammyError) || error.error_code !== 400)
      throw error;
    ctx.logger.warn("telegram_rich_card_fallback", sanitizeErrorForLog(error));
    const render = (text: string) => renderForPlatform(text, ctx.platform);
    const chunks = chunkResponse(
      renderCardText(card),
      ctx.platform,
      render,
    ).map(render);
    if (chunks.length === 0) return ctx.sendHtmlText(chatId, "");
    let last!: Pick<Message, "message_id">;
    for (const html of chunks) {
      // react-doctor-disable-next-line async-await-in-loop -- fallback text chunks must land in order
      last = await ctx.sendHtmlText(chatId, html);
    }
    return last;
  }
}
