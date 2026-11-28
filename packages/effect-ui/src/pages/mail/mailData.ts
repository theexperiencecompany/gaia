import { Schema } from "effect";

/**
 * The mail data the list and the reader read, and the pure transforms over it,
 * ported from apps/web/src/features/mail/utils/mailUtils.ts, useEmailGrouping,
 * components/GmailBody.tsx and utils/sanitizeEmailHtml.ts.
 *
 * The response Schemas describe what `GET /gmail/messages`,
 * `GET /gmail/message/{id}` and `GET /gmail/thread/{id}` forward: Gmail's own
 * message keys plus the derived ones. `payload` is third-party data, so it
 * stays `Unknown` here and `decodeEmailBody` reads it defensively.
 */

/** The canonical first page the web store fetches. */
export const MAIL_PAGE_SIZE = 20;

/**
 * The path `mailApi.fetchEmails` requests: `max_results` first, then the page
 * token only when there is one.
 */
export const messagesPath = (pageToken: string | null): string =>
  `/gmail/messages?max_results=${MAIL_PAGE_SIZE}${
    pageToken === null ? "" : `&pageToken=${encodeURIComponent(pageToken)}`
  }`;

/** One Gmail message as the list and the reader read it. */
export const EmailSummary = Schema.Struct({
  id: Schema.String,
  from: Schema.String,
  subject: Schema.String,
  time: Schema.String,
  labelIds: Schema.optional(Schema.Array(Schema.String)),
  snippet: Schema.optional(Schema.String),
  threadId: Schema.optional(Schema.String),
  payload: Schema.optional(Schema.Unknown),
});

export type EmailSummary = typeof EmailSummary.Type;

/** One `GET /gmail/messages` page. */
export const EmailPage = Schema.Struct({
  emails: Schema.Array(EmailSummary),
  nextPageToken: Schema.NullOr(Schema.String),
});

export type EmailPage = typeof EmailPage.Type;

export const GmailMessagesResponse = Schema.Struct({
  messages: Schema.Array(EmailSummary),
  nextPageToken: Schema.optional(Schema.NullOr(Schema.String)),
});

export const GmailMessageResponse = Schema.Struct({
  message: Schema.NullOr(EmailSummary),
  status: Schema.optional(Schema.String),
});

export const GmailThreadResponse = Schema.Struct({
  thread: Schema.Struct({
    messages: Schema.optional(Schema.Array(EmailSummary)),
  }),
});

export const BulkSummariesResponse = Schema.Struct({
  emails: Schema.Record(Schema.String, Schema.Unknown),
});

const recordOf = (value: unknown): Record<string, unknown> | null =>
  typeof value === "object" && value !== null
    ? (value as Record<string, unknown>)
    : null;

const decodeBase64 = (value: string): string => {
  try {
    const decoded = atob(value.replace(/-/g, "+").replace(/_/g, "/"));
    return decodeURIComponent(escape(decoded));
  } catch {
    return "";
  }
};

/**
 * The message HTML the React reader injects into its shadow root: the first
 * `text/html` part, else the payload body. `null` when neither carries data.
 */
export const decodeEmailBody = (email: EmailSummary | null): string | null => {
  if (email === null) return null;
  const payload = recordOf(email.payload);
  if (payload === null) return null;

  const parts = Array.isArray(payload.parts) ? payload.parts : [];
  const htmlPart = parts
    .map(recordOf)
    .find((part) => part?.mimeType === "text/html");
  const partData = recordOf(htmlPart?.body)?.data;

  if (typeof partData === "string" && partData !== "") {
    return decodeBase64(partData);
  }

  const bodyData = recordOf(payload.body)?.data;
  if (typeof bodyData === "string" && bodyData !== "") {
    return decodeBase64(bodyData);
  }

  return null;
};

/**
 * `he.decode`, with the browser's own entity table. There is no DOM in the
 * test environment, where the value is returned as written.
 */
export const decodeEntities = (value: string): string => {
  if (!value.includes("&") || typeof document === "undefined") return value;
  const element = document.createElement("textarea");
  element.innerHTML = value;
  return element.value;
};

const ALLOWED_TAGS = new Set([
  "a",
  "abbr",
  "address",
  "article",
  "aside",
  "b",
  "bdi",
  "bdo",
  "big",
  "blockquote",
  "br",
  "caption",
  "center",
  "cite",
  "code",
  "col",
  "colgroup",
  "dd",
  "del",
  "details",
  "dfn",
  "div",
  "dl",
  "dt",
  "em",
  "figcaption",
  "figure",
  "font",
  "footer",
  "form",
  "h1",
  "h2",
  "h3",
  "h4",
  "h5",
  "h6",
  "header",
  "hr",
  "i",
  "img",
  "ins",
  "kbd",
  "li",
  "main",
  "mark",
  "nav",
  "ol",
  "p",
  "pre",
  "q",
  "s",
  "samp",
  "section",
  "small",
  "span",
  "strike",
  "strong",
  "sub",
  "summary",
  "sup",
  "table",
  "tbody",
  "td",
  "tfoot",
  "th",
  "thead",
  "time",
  "tr",
  "tt",
  "u",
  "ul",
  "var",
  "wbr",
]);

/** Subtrees removed whole: they load resources or script, or restyle the page. */
const REMOVED_TAGS = new Set([
  "base",
  "embed",
  "frame",
  "frameset",
  "iframe",
  "input",
  "link",
  "math",
  "meta",
  "noscript",
  "object",
  "script",
  "select",
  "style",
  "svg",
  "template",
  "textarea",
  "title",
]);

const ALLOWED_ATTRS = new Set([
  "abbr",
  "align",
  "alt",
  "bgcolor",
  "border",
  "cellpadding",
  "cellspacing",
  "class",
  "color",
  "colspan",
  "datetime",
  "dir",
  "face",
  "height",
  "href",
  "id",
  "lang",
  "rel",
  "rowspan",
  "size",
  "span",
  "src",
  "start",
  "style",
  "target",
  "title",
  "type",
  "valign",
  "width",
]);

const SAFE_PROTOCOLS = new Set([
  "http:",
  "https:",
  "mailto:",
  "tel:",
  "cid:",
  "data:",
]);

const safeUrl = (raw: string): boolean => {
  const value = raw.trim();
  if (value === "") return false;
  try {
    const url = new URL(value, "https://mail.invalid/");
    if (!SAFE_PROTOCOLS.has(url.protocol)) return false;
    return url.protocol !== "data:" || /^data:image\//i.test(value);
  } catch {
    return false;
  }
};

const cleanElement = (element: Element): void => {
  for (const child of Array.from(element.children)) {
    const tag = child.tagName.toLowerCase();

    if (REMOVED_TAGS.has(tag)) {
      child.remove();
      continue;
    }

    if (!ALLOWED_TAGS.has(tag)) {
      cleanElement(child);
      child.replaceWith(...Array.from(child.childNodes));
      continue;
    }

    for (const attribute of Array.from(child.attributes)) {
      const name = attribute.name.toLowerCase();
      if (name.startsWith("on") || !ALLOWED_ATTRS.has(name)) {
        child.removeAttribute(attribute.name);
        continue;
      }
      if ((name === "href" || name === "src") && !safeUrl(attribute.value)) {
        child.removeAttribute(attribute.name);
      }
    }

    cleanElement(child);
  }
};

/**
 * The React path runs DOMPurify over the decoded HTML. This allowlist does the
 * same job with the browser's parser: unknown elements are unwrapped, and
 * script-bearing subtrees, event handlers and unsafe URLs are dropped.
 */
export const sanitizeEmailHtml = (html: string): string => {
  if (typeof DOMParser === "undefined") return "";
  const doc = new DOMParser().parseFromString(html, "text/html");
  cleanElement(doc.body);
  return doc.body.innerHTML;
};

export const parseEmail = (
  from: string | undefined,
): { readonly name: string; readonly email: string } => {
  if (!from) return { name: "", email: "" };

  const match = from.match(/^(.*?)\s*<(.+?)>$/) || from.match(/(.+)/);

  if (match) {
    return {
      name: match[1] ? match[1].trim().replace(/^"|"$/g, "") : "",
      email: match[2] || "",
    };
  }

  return { name: "", email: from };
};

export const formatTime = (timestamp: string): string => {
  const date = new Date(timestamp);
  const now = new Date();

  const diffSeconds = Math.floor((now.getTime() - date.getTime()) / 1000);
  const diffMinutes = Math.floor(diffSeconds / 60);
  const diffHours = Math.floor(diffMinutes / 60);
  const diffDays = Math.floor(diffHours / 24);
  const diffMonths =
    now.getMonth() -
    date.getMonth() +
    12 * (now.getFullYear() - date.getFullYear());
  const diffYears = now.getFullYear() - date.getFullYear();

  if (diffSeconds < 60) return "Just now";
  if (diffMinutes < 60) return `${diffMinutes}m ago`;
  if (diffHours < 24) return `${diffHours}h ago`;
  if (diffDays < 7) return `${diffDays}d ago`;
  if (diffMonths < 1)
    return date.toLocaleDateString("en-US", { month: "short", day: "numeric" });
  if (diffYears < 1)
    return date.toLocaleDateString("en-US", { month: "short", day: "numeric" });

  return date.toLocaleDateString("en-US", {
    year: "numeric",
    month: "short",
    day: "numeric",
  });
};

export type MailListItem =
  | { readonly type: "header"; readonly label: string }
  | { readonly type: "email"; readonly email: EmailSummary };

/** `useEmailGrouping`, boundaries included. */
export const groupEmails = (
  emails: readonly EmailSummary[],
): readonly MailListItem[] => {
  if (emails.length === 0) return [];

  const today = new Date();
  today.setHours(0, 0, 0, 0);

  const yesterday = new Date(today);
  yesterday.setDate(yesterday.getDate() - 1);

  const lastWeekStart = new Date(today);
  lastWeekStart.setDate(lastWeekStart.getDate() - 7);

  const lastMonthStart = new Date(today);
  lastMonthStart.setDate(lastMonthStart.getDate() - 30);

  const todayEmails: EmailSummary[] = [];
  const yesterdayEmails: EmailSummary[] = [];
  const lastWeekEmails: EmailSummary[] = [];
  const lastMonthEmails: EmailSummary[] = [];
  const olderEmails: EmailSummary[] = [];

  emails.forEach((email) => {
    const emailDate = new Date(email.time);

    if (emailDate >= today) {
      todayEmails.push(email);
    } else if (emailDate >= yesterday) {
      yesterdayEmails.push(email);
    } else if (emailDate >= lastWeekStart) {
      lastWeekEmails.push(email);
    } else if (emailDate >= lastMonthStart) {
      lastMonthEmails.push(email);
    } else {
      olderEmails.push(email);
    }
  });

  const items: MailListItem[] = [];
  const push = (label: string, section: readonly EmailSummary[]) => {
    if (section.length === 0) return;
    items.push({ type: "header", label });
    section.forEach((email) => items.push({ type: "email", email }));
  };

  push("Today", todayEmails);
  push("Yesterday", yesterdayEmails);
  push("Last 7 Days", lastWeekEmails);
  push("Last 30 Days", lastMonthEmails);
  push("Older", olderEmails);

  return items;
};
