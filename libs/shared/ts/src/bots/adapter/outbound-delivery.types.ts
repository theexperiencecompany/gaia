/** A file to deliver, by where its bytes are: a URL, or an artifact of a conversation. */
export type OutboundAttachment = {
  filename: string;
  content_type?: string | null;
  caption?: string | null;
} & (
  | { url: string; conversation_id?: never; path?: never }
  | { url?: never; conversation_id: string; path: string }
);
