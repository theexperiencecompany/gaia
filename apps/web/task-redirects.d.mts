/**
 * Types for `task-redirects.mjs`. The plain-js lives next to `next.config.mjs`,
 * which cannot import TS modules.
 */
export function taskRedirects(): Array<{
  source: string;
  has?: Array<{ type: "query"; key: string; value: string }>;
  destination: string;
  permanent: false;
}>;
