/** What the voice worker sends the page: which conversation this is, its title, and what it shows. */
export const VOICE_STREAM_TOPIC = "backend-stream-event";
export const CONVERSATION_ID_TOPIC = "conversation-id";
export const CONVERSATION_TITLE_TOPIC = "conversation-description";

/** LiveKit's own topic for words that are sent, not spoken. */
export const LK_CHAT_TOPIC = "lk.chat";
/** Which stretch of speech a transcription belongs to. */
export const LK_SEGMENT_ID = "lk.segment_id";
