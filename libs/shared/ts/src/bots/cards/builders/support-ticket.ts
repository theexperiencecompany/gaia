import type { SupportTicketDraft } from "../../../api/generated";
import type { Card } from "../types";

export type SupportTicketData = SupportTicketDraft;

const DRAFT_TITLE: Record<SupportTicketData["type"], string> = {
  support: "Support ticket draft",
  feature: "Feature request draft",
};
const DESCRIPTION_CITE = "Description";

function ticketCard(ticket: SupportTicketData): Card {
  return {
    title: DRAFT_TITLE[ticket.type],
    accent: "brand",
    blocks: [
      { kind: "fields", fields: [{ label: "Title", value: ticket.title }] },
      {
        kind: "quote",
        markdown: ticket.description,
        collapsible: true,
        cite: DESCRIPTION_CITE,
      },
    ],
    actions: [],
  };
}

/** The ticket the agent drafted, one card per ticket, as the web card shows it. */
export function buildSupportTicketCards(tickets: SupportTicketData[]): Card[] {
  return tickets.map(ticketCard);
}
