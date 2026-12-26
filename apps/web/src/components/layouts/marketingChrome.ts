import {
  DESKTOP_LOGIN_PATH,
  LOGIN_PATH,
  LOGIN_RETURN_PATH,
  SIGNUP_PATH,
} from "@/features/auth/constants";

/** Pages that render with no marketing navbar or footer: a sign-in card, or an instance's own form. */
const BARE_ROUTES = new Set([
  DESKTOP_LOGIN_PATH,
  LOGIN_PATH,
  LOGIN_RETURN_PATH,
  SIGNUP_PATH,
]);

/** Whether a landing-group page renders inside the hosted marketing navbar and footer. */
export function showsMarketingChrome(pathname: string): boolean {
  return !BARE_ROUTES.has(pathname);
}
