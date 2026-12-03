const API_ORIGIN =
  process.env.GAIA_API_URL ??
  `http://localhost:${process.env.API_PORT ?? "8000"}`;

/** Absolute URL for the worktree's API; request sends no browser cookies. */
export const apiUrl = (path: string): string =>
  new URL(path, `${API_ORIGIN}/`).toString();
