/** What the message box is open for. */
export interface Writing {
  initial?: string;
  onSend: (words: string) => void;
  /** Closed without sending. */
  onLeave: () => void;
}
