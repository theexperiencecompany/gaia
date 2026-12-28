import DOMPurify from "dompurify";

/** Tags the html profile keeps that would ask for input, load a sheet or redirect the page. */
const FORBIDDEN_TAGS = [
  "form",
  "input",
  "button",
  "select",
  "option",
  "textarea",
  "base",
  "meta",
  "link",
];

/** Third-party email HTML with nothing left to run, submit or fill in. */
export function sanitizeEmailHtml(html: string): string {
  return DOMPurify.sanitize(html, {
    USE_PROFILES: { html: true },
    FORBID_TAGS: FORBIDDEN_TAGS,
  });
}
