export interface Option {
  readonly value: string;
  readonly label: string;
}

export interface Question {
  readonly id: string;
  readonly fieldName: string;
  readonly lines: (options: {
    readonly profession: string | undefined;
    readonly firstName: string | undefined;
  }) => readonly string[];
}

export interface PersistedState {
  responses: Record<string, string>;
  questionIndex: number;
  selectedNeeds: string[];
  otherNeed: string;
  preferencesPersisted: boolean;
  paidRevealAcked: boolean;
  platformsConfirmed: boolean;
  connectedPlatform: string | null;
}

export interface TranscriptMessage {
  readonly id: string;
  readonly type: "bot" | "user";
  readonly content: readonly string[];
}
