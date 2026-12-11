const CONFIGURED =
  process.env.GAIA_API_URL ?? process.env.NEXT_PUBLIC_API_BASE_URL;

/** The worktree's API origin, without the `/api/v1` prefix. */
export function apiBaseUrl(): string {
  if (CONFIGURED) {
    return CONFIGURED.replace(/\/api\/v1\/?$/, "").replace(/\/$/, "");
  }
  return `http://localhost:${process.env.API_PORT ?? "8000"}`;
}

/** Absolute URL for the worktree's API; request sends no browser cookies. */
export const apiUrl = (path: string): string =>
  `${apiBaseUrl()}${path.startsWith("/") ? path : `/${path}`}`;
