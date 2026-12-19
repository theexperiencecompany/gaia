export interface Conversation {
  id: string;
  title: string;
  createdAt: string;
  updatedAt: string;
  isUnread: boolean;
  isStarred: boolean;
  awaitingApproval: boolean;
}
