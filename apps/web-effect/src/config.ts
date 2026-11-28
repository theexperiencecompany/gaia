/**
 * The API base the host points `Api` at. The default is same-origin so the Vite
 * dev/preview proxy can forward it; a deployed host sets `VITE_API_BASE_URL`.
 */
export const apiBaseUrl =
  (import.meta.env.VITE_API_BASE_URL as string | undefined) ?? "/api/v1";
