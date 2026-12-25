import { LOGIN_PATH } from "../constants";

/** The sign-in page, returning to returnUrl (a path on this site) once signed in. */
export function loginHref(returnUrl: string): string {
  return `${LOGIN_PATH}?return_url=${encodeURIComponent(returnUrl)}`;
}
