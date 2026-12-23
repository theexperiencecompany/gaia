/** How an app's sign-in ended, read from the address the server sent the phone back to. */
export function readConnectReturn(
  url: string,
): "connected" | "dismissed" | "error" {
  const params = new URLSearchParams(url.split("?")[1] ?? "");
  if (
    params.get("oauth_success") === "true" ||
    params.get("status") === "connected"
  )
    return "connected";
  return params.get("oauth_error") === "cancelled" ? "dismissed" : "error";
}

/** What an /integrations path asks for: one app's connect, or the list; null for any other path. */
export function readIntegrationsPath(
  path: string,
): { connect: string | null } | null {
  const [pathname, query = ""] = path.split("?");
  if (pathname !== "/integrations") return null;
  return { connect: new URLSearchParams(query).get("connect") };
}
