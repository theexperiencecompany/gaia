import { trimTrailingSlashes } from "@shared/utils/trailingSlashes";

// Its own module: a page that only links to the API needs the address, not the client.
if (!process.env.NEXT_PUBLIC_API_BASE_URL) {
  throw new Error(
    "Missing required environment variable: NEXT_PUBLIC_API_BASE_URL",
  );
}

/** The configured base, without a trailing slash: `https://api.…/api/v1`. */
export const apiBaseUrl = trimTrailingSlashes(
  process.env.NEXT_PUBLIC_API_BASE_URL,
);
