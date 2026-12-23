/**
 * Canonical filenames for bundled integration logos — the single source of truth for which
 * file represents each integration. Each value is a path under /images/icons/ on the website,
 * which the phone loads from there.
 *
 * For new integrations: add the asset under apps/web/public/images/icons/ and an entry here.
 */
export const INTEGRATION_LOGO_FILES: Record<string, string> = {
  gmail: "gmail.webp",
  googledocs: "googledocs.webp",
  googledrive: "googledrive.webp",
  googlesheets: "googlesheets.webp",
  search: "google.webp",
  weather: "weather.webp",
  notion: "notion.webp",
  twitter: "twitter.webp",
  linkedin: "linkedin.svg",
  googlecalendar: "googlecalendar.webp",
  github: "github.png",
  reddit: "reddit.svg",
  airtable: "airtable.svg",
  linear: "linear.svg",
  slack: "slack.svg",
  hubspot: "hubspot.svg",
  googletasks: "googletasks.webp",
  todoist: "todoist.svg",
  microsoft_teams: "microsoft_teams.svg",
  googlemeet: "googlemeet.webp",
  zoom: "zoom.svg",
  google_maps: "google_maps.webp",
  asana: "asana.svg",
  trello: "trello.svg",
  instagram: "instagram.svg",
  clickup: "clickup.svg",
  deepwiki: "deepwiki.webp",
  context7: "context7.png",
  hackernews: "hackernews.png",
  instacart: "instacart.png",
  yelp: "yelp.png",
  vercel: "vercel.svg",
  perplexity: "perplexity.png",
  figma: "figma.svg",
  posthog: "posthog.svg",
};

/**
 * Direct external URLs for integrations whose logos are not hosted in
 * /public/images/icons/.
 */
const INTEGRATION_LOGO_EXTERNAL_URLS: Record<string, string> = {
  agentmail:
    "https://t0.gstatic.com/faviconV2?client=SOCIAL&type=FAVICON&fallback_opts=TYPE,SIZE,URL&url=http://agentmail.to&size=256",
  calcom: "https://www.google.com/s2/favicons?domain=cal.com&sz=128",
  calendly: "https://www.google.com/s2/favicons?domain=calendly.com&sz=128",
  outlook: "https://www.google.com/s2/favicons?domain=outlook.live.com&sz=128",
  jira: "https://www.google.com/s2/favicons?domain=jira.atlassian.com&sz=128",
  dropbox: "https://www.google.com/s2/favicons?domain=dropbox.com&sz=128",
};

/**
 * Resolve the web-relative path for an integration logo (e.g. `/images/icons/slack.svg`).
 * Returns null when the integration is not in the registry.
 */
export function getWebIntegrationLogoPath(key: string): string | null {
  const external = INTEGRATION_LOGO_EXTERNAL_URLS[key];
  if (external) return external;
  const file = INTEGRATION_LOGO_FILES[key];
  if (!file) return null;
  return `/images/icons/${file}`;
}
