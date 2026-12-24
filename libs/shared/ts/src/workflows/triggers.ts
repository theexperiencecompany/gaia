import type {
  TriggerConfigFieldSchema,
  WorkflowTriggerResponse,
} from "../api/generated";

/** Trigger helpers with no UI dependency, for every client. */

// ---------------------------------------------------------------------------
// Schema types
// ---------------------------------------------------------------------------

export type TriggerFieldSchema = TriggerConfigFieldSchema;
export type TriggerSchema = WorkflowTriggerResponse;

// ---------------------------------------------------------------------------
// Display helpers
// ---------------------------------------------------------------------------

/**
 * Convert a snake_case integration id into a Title-Cased display label.
 * Keeps two-letter caps (e.g. `github` stays as "Github" — callers that
 * want exact branding should map specific ids upstream).
 */
export function formatIntegrationLabel(integrationId: string): string {
  if (!integrationId) return "";
  return integrationId
    .split("_")
    .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
    .join(" ");
}

/** The trigger with this slug, in GAIA's spelling or Composio's. */
export function findTriggerSchema(
  schemas: TriggerSchema[] | undefined,
  slugOrComposioSlug: string,
): TriggerSchema | undefined {
  if (!schemas || !slugOrComposioSlug) return undefined;
  return schemas.find(
    (s) =>
      s.slug === slugOrComposioSlug || s.composio_slug === slugOrComposioSlug,
  );
}
