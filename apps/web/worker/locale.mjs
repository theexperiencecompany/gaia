/**
 * The visitor's language, as far as it changes a page. Only the translated pages read it (next-intl
 * redirects an unprefixed one by the cookie, then by Accept-Language), so only they are cached per language.
 */

const LOCALE_COOKIE = "NEXT_LOCALE";
/** Carries the page's language cookie through the cache, which stores no response that sets one. */
const STASHED_COOKIE = "x-gaia-locale-cookie";
const ENGLISH = "en";

function cookieValue(request, name) {
  const pair = (request.headers.get("cookie") ?? "").split(/;\s*/).find((part) => part.startsWith(`${name}=`));
  return pair?.slice(name.length + 1);
}

/** Every English-only header picks the same page, so those visitors share one copy. */
function acceptedLanguages(request) {
  const header = request.headers.get("accept-language") ?? "";
  const languages = header.split(",").map((range) => range.split(";")[0].trim().toLowerCase());
  const englishOnly = languages.every((language) => language === "" || language.split("-")[0] === ENGLISH);
  return englishOnly ? ENGLISH : header;
}

/** The cache-key props of a page: empty for one that reads the same in every language. */
export function localeProps(request, translated) {
  if (!translated) return {};
  return { cookieLocale: cookieValue(request, LOCALE_COOKIE) ?? "", acceptLanguage: acceptedLanguages(request) };
}

/** The request as the props describe it, so what the app renders depends on nothing outside the cache key. */
export function withLocaleProps(request, { cookieLocale = "", acceptLanguage = ENGLISH }) {
  const keyed = new Request(request);
  keyed.headers.set("accept-language", acceptLanguage);
  if (cookieLocale) keyed.headers.set("cookie", `${LOCALE_COOKIE}=${cookieLocale}`);
  else keyed.headers.delete("cookie");
  return keyed;
}

/** Move the language cookie off a response the cache should store. */
export function stashLocaleCookie(response) {
  const cookies = response.headers.getSetCookie();
  if (cookies.length !== 1 || !cookies[0].startsWith(`${LOCALE_COOKIE}=`)) return response;
  response.headers.delete("set-cookie");
  response.headers.set(STASHED_COOKIE, cookies[0]);
  return response;
}

/** Give the stashed cookie back to a visitor who does not hold it yet. */
export function applyLocaleCookie(request, cached) {
  const response = new Response(cached.body, cached);
  const cookie = response.headers.get(STASHED_COOKIE);
  response.headers.delete(STASHED_COOKIE);
  if (cookie && !cookie.startsWith(`${LOCALE_COOKIE}=${cookieValue(request, LOCALE_COOKIE)};`))
    response.headers.append("set-cookie", cookie);
  return response;
}
