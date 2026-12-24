/**
 * Integration system types and interfaces
 * Shared between web and mobile applications.
 * Synced with backend integration models.
 */

/**
 * Integration category values - synced with backend INTEGRATION_CATEGORIES
 * (apps/api/app/services/integrations/category_inference_service.py)
 */
import type {
  CommunityIntegrationCreator,
  CommunityIntegrationItem,
  IntegrationConnectionState,
  IntegrationTool,
  MyIntegrationItem,
  PublicIntegrationDetailResponse,
} from "../api/generated";

export type {
  CreateCustomIntegrationRequest,
  IntegrationTool,
  IntegrationToolApproval,
  IntegrationToolsResponse,
  MyIntegrationItem,
  MyIntegrationsResponse,
} from "../api/generated";

export type IntegrationCategory =
  | "productivity"
  | "communication"
  | "developer"
  | "analytics"
  | "finance"
  | "ai-ml"
  | "education"
  | "personal"
  | "capabilities"
  | "other";

/**
 * Connection state of one integration for one user. `expired` means it was
 * connected and the upstream grant died — the UI must offer Reconnect, not a
 * first-time Connect. Synced with the backend `IntegrationStatus` plus the
 * derived `not_connected` (no record at all).
 */
export type IntegrationStatusValue =
  | "connected"
  | "not_connected"
  | "created"
  | "expired";

export type { IntegrationConnectionData } from "../api/generated";

export type IntegrationAuthType = "oauth" | "bearer" | "none";

export type IntegrationManagedBy = MyIntegrationItem["managedBy"];

export type IntegrationCreator = CommunityIntegrationCreator;

export interface Integration {
  id: string;
  name: string;
  description: string;
  category: IntegrationCategory;
  status: IntegrationStatusValue;
  slug: string;
  isSpecial?: boolean;
  displayPriority?: number;
  includedIntegrations?: string[];
  isFeatured?: boolean;
  managedBy?: IntegrationManagedBy;
  available?: boolean;
  authType?: IntegrationAuthType;
  source?: "platform" | "custom";
  requiresAuth?: boolean;
  isPublic?: boolean;
  createdBy?: string;
  tools?: IntegrationTool[];
  iconUrl?: string;
  creator?: IntegrationCreator | null;
}

export type CommunityIntegration = CommunityIntegrationItem;

/**
 * Per-user connection status for one integration, derived from the personalized
 * catalog. Consumed by web's `useIntegrations.getIntegrationStatus`.
 */
export interface IntegrationStatusRecord {
  integrationId: string;
  connected: boolean;
  /** The raw backend status. */
  status: IntegrationStatusValue;
  /**
   * The state the server decided this integration is in. `connected` alone cannot
   * tell a never-connected integration from one whose grant died, so any surface
   * rendering a CTA reads this instead of saying "Connect" for both.
   */
  connectionState: IntegrationConnectionState;
  lastConnected?: string;
  error?: string;
  metadata?: Record<string, unknown>;
}

/**
 * One integration as it pertains to the current user: catalog metadata plus
 * their connection `status`, without the heavy per-tool schemas (only
 * `toolCount`). Backed by `GET /integrations/me`; mirrors the backend
 * `MyIntegrationItem`. Fetch full tools on demand from
 * `GET /integrations/{id}/tools` (`IntegrationToolsResponse`).
 */

/**
 * The full integration catalog personalized for one user (platform + their own
 * custom integrations), each carrying connection status. Replaces the
 * client-side merge of /config + /status + /users/me/integrations.
 */

/**
 * Full tool list for a single integration, fetched on demand from
 * `GET /integrations/{id}/tools`. Mirrors the backend `IntegrationToolsResponse`.
 */

export type PublicIntegrationResponse = PublicIntegrationDetailResponse;
