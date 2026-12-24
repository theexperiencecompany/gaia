import type {
  PublicWorkflowCard,
  WorkflowCreator,
  WorkflowStepOutput,
  WorkflowWithIntegrations,
} from "../api/generated";

export type {
  TriggerConfig,
  WorkflowListResponse,
  WorkflowResponse,
} from "../api/generated";

export type ContentCreator = WorkflowCreator;

export type WorkflowStep = WorkflowStepOutput;

export type Workflow = WorkflowWithIntegrations;

export type CommunityWorkflow = PublicWorkflowCard;
