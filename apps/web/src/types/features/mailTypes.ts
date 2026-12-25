import type { EmailComposeCard } from "@shared/api/generated";

export interface EmailBody {
  size: number;
  data?: string;
  attachmentId?: string;
}

export type EmailComposeData = EmailComposeCard;
