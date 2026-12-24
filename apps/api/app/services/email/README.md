# Platform Email Service

All transactional email GAIA sends (welcome, support, subscription, re-engagement) flows through this package. It is **not** the user's Gmail — that lives in `app/services/mail/` and sends on behalf of the user via Composio.

## Architecture

```
app/services/email/
├── models.py        EmailMessage — provider-agnostic message shape
├── service.py       send_email(), can_email_users(), render_email_template() (Jinja2, app/templates/)
├── senders.py       Domain senders — one function per email GAIA sends
└── providers/
    ├── base.py                  EmailProvider and MarketingContactsProvider protocols
    ├── resend_provider.py       Resend adapter (default; also keeps the marketing audience)
    ├── cloudflare_provider.py   Cloudflare adapter: posts to the Worker in apps/email-worker
    └── __init__.py              get_email_provider(), get_marketing_contacts()
```

Call sites never touch a provider SDK. They call a domain sender (or `send_email()` with an `EmailMessage`), and `EMAIL_PROVIDER` picks the adapter.

```
send_email(EmailMessage) ──> get_email_provider() ──┬─> ResendEmailProvider ──> Resend
                                                    └─> CloudflareEmailProvider ──> gaia-email Worker
                                                          one Workflow per email ──> email-sdk ──> Cloudflare
```

Sender identities (`FOUNDER_SENDER`, `SUPPORT_SENDER`) and brand URLs live in `app/constants/email.py`.

## What the Worker owns

Once it answers 202 the email is stored, and the API is done.

- **Repeats.** The delivery's id is a hash of the idempotency key, kept 3 days. Cloudflare Email Sending has no idempotency of its own.
- **Retries.** A rate limit, a spent daily limit, unfinished setup or an internal error is retried from 30 seconds up to an hour apart, for just over 24 hours.
- **Stops.** Any other refusal, or a send whose outcome was lost, ends the delivery and is reported to `POST /api/v1/webhook/email/undelivered`, which feeds the same grouped Slack alerts as undelivered bot messages. The alert's envelope id is the delivery id. After fixing the cause, send it again with `wrangler workflows instances restart gaia-email-delivery <id>` (kept 14 days). An unknown outcome is never resent by itself: that could mail someone twice.

## Adding or replacing a provider

1. Create `providers/<name>_provider.py` with a class implementing `EmailProvider`. It must be fully async (wrap sync SDKs in `asyncio.to_thread`), raise on failure, send an `idempotency_key` once in 24 hours, and keep provider types inside its module.
2. Add it to `EmailProviderName` (`app/constants/email.py`) and `_PROVIDER_FACTORIES` (`providers/__init__.py`).
3. Add its credentials to `app/config/settings.py` as optional fields.
4. Set `EMAIL_PROVIDER=<name>`.

A provider that email-sdk supports needs no Python: add its adapter in `apps/email-worker/src/mailer.ts` and its error codes in `src/failure.ts`, which decide what is retried.

## Adding a new email type

1. Add a Jinja2 template to `app/templates/`.
2. Add a sender function to `senders.py`: render via `render_email_template()`, build an `EmailMessage` with a sender constant from `app/constants/email.py`, and `await send_email(...)`.
3. Export it from `__init__.py` and import it from `app.services.email` at the call site.

## Error semantics

- `send_email()` raises on failure. Each domain sender decides its own policy (e.g. signup emails are caught at the call site so signup never fails on email errors; support notifications are per-recipient best-effort).
- `send_email()` drops recipients on reserved top-level domains (`.local`, `.test`): nobody can receive there, and each bounce costs the sending domain its reputation.
- `add_marketing_contact()` records a failure and re-raises. The audience lives in Resend whichever provider sends; without `RESEND_AUDIENCE_ID` it logs and skips.
- Senders contain no business policy beyond composing the email — e.g. the inactive-user throttle (7/14-day rules) lives with its caller in `app/workers/tasks/user_tasks.py`.
