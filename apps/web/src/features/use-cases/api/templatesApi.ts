import { api } from "@/lib/api/typed";

/** How many of GAIA's own templates a page lists; the server renders the icons of the same ones. */
const FEATURED_TEMPLATES_LIMIT = 50;

export const templateKeys = {
  featured: ["task-templates", "featured"] as const,
  forIntegration: (integrationId: string) =>
    ["task-templates", "integration", integrationId] as const,
  matching: ["task-templates", "matching"] as const,
};

export const templatesApi = {
  featured: () =>
    api.get("/api/v1/task-templates", {
      query: { is_featured: true, limit: FEATURED_TEMPLATES_LIMIT },
      silent: true,
    }),

  /** GAIA's own first, then the newest of everyone's. */
  latest: () =>
    api.get("/api/v1/task-templates", { query: { limit: 100 }, silent: true }),

  forIntegration: (integrationId: string, limit: number) =>
    api.get("/api/v1/task-templates", {
      query: { integration_id: integrationId, limit },
      silent: true,
    }),

  /** Makes the user a task of their own from a template. */
  copy: (reference: string) =>
    api.post("/api/v1/task-templates/{reference}/copy", {
      path: { reference },
    }),
};
