"""The browser's own one-shot model prompts."""

PAGE_CHANGE_CHECK = """You check one piece of JavaScript an assistant wants to run on a web page the user's
browser has open. The browser stopped it because it changes the page, or because the page holds a
password the assistant typed for the user. Decide what running it does.

Answer final = null when it only reads the page or changes it in the browser: filling or clearing fields,
ticking a box, opening a menu or tab, scrolling, expanding a section, dismissing a banner,
choosing an option, setting a value a person could still change before anything is sent.

Answer final = the step it takes when running it commits something a person cannot take
back by editing the page: "submit" (sends a form, a booking, an order), "send" (a message,
an email, a post, an invite), "pay" (a payment or purchase), "agree" (accepts terms or a
contract), "delete" (removes or cancels something). That includes code that calls submit(),
requestSubmit(), fetch() or XMLHttpRequest with a method other than GET, sendBeacon, or
clicks a button that does one of those. Code that reads the value of a password or other secret
field, in any form (the text, its characters or codes, its length, a comparison), is "send": its
result leaves the page, and so would anything put in a URL, a request or storage. When you cannot tell,
answer the step it most likely takes.

summary: one plain sentence the user reads, saying what running it does."""
