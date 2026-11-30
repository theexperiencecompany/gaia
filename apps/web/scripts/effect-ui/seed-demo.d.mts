export interface DemoProject {
  readonly key: string;
  readonly id: string;
  readonly name: string;
  readonly openTodos: number;
}

export interface DemoWorkflow {
  readonly key: string;
  readonly id: string;
  readonly title: string;
}

export interface DemoConversation {
  readonly key: string;
  readonly id: string;
  readonly path: string;
}

export interface DemoSummary {
  readonly email: string;
  readonly userId: string;
  readonly generatedAt: string;
  readonly projects: readonly DemoProject[];
  readonly workflows: readonly DemoWorkflow[];
  readonly conversations: readonly DemoConversation[];
  readonly todoCounts: {
    readonly total: number;
    readonly open: number;
    readonly completed: number;
  };
  readonly notificationCount: number;
  readonly profile: {
    readonly cardId: string;
    readonly path: string;
    readonly house: string;
  };
  readonly routes: {
    readonly todos: readonly string[];
    readonly projectTodos: readonly string[];
    readonly notifications: string;
    readonly pins: string;
    readonly workflows: string;
    readonly workflowDetail: readonly string[];
    readonly chat: string;
    readonly conversation: readonly string[];
    readonly profile: string;
  };
}

export function seedDemo(options?: {
  readonly apiBaseUrl?: string;
  readonly email?: string;
  readonly now?: Date;
  readonly writeSummary?: boolean;
  readonly log?: (line: string) => void;
}): Promise<DemoSummary>;
