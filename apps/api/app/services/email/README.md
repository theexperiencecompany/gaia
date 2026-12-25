# Platform Email Service

All transactional email GAIA sends (welcome, support, subscription, re-engagement) flows through this package. It is **not** the user's Gmail — that lives in `app/services/mail/` and sends on behalf of the user via Composio.

## Architecture

```
app/models/email_models.py   EmailMessage — provider-agnostic message shape
app/services/email/
├── service.py       send_email(), can_email_users(), forget_recipient(), render_email_template() (Jinja2, app/templates/)
├── senders.py       Domain senders — one function per email GAIA sends
└── providers/
    ├── base.py                  EmailProvider and MarketingContactsProvider protocols
    ├── resend_provider.py       Resend adapter (default; also keeps the old marketing audience)
    ├── cloudflare_provider.py   Cloudflare Email Sending adapter
    └── __init__.py              get_email_provider(), get_marketing_contacts()
```

Call sites never touch a provider. They call a domain sender (or `send_email()` with an `EmailMessage`), which owes the email to the outbox (`app/services/outbox/`). The outbox hands it to the adapter `EMAIL_PROVIDER` names.

```
send_email(EmailMessage) ──> outbox row ──> drain (every 10 s) ──> get_email_provider() ──┬─> Resend
                                                                                          └─> Cloudflare
```

So every email, whichever provider sends it:

- is sent once per `idempotency_key`, however often it is asked for;
- commits with the change that caused it, when sent inside a unit of work;
- is retried from 30 seconds apart, doubling, for about four hours, then dropped: a brief a day late is worse than none;
- is dropped, not sent, when the account it goes to is waiting to be erased: `drain.py` asks on every attempt, so callers need not. The deletion's own email is an effect of its own (`account_deletion_email`) and goes only while that deletion stands;
- lands in a `failed` row that raises the "An outbox effect failed for good" alert when it could not be sent.

Sender identities (`FOUNDER_SENDER`, `SUPPORT_SENDER`) and brand URLs live in `app/constants/email.py`.

## Adding a provider

1. Create `providers/<name>_provider.py` with a class implementing `EmailProvider`. It must be fully async (wrap sync SDKs in `asyncio.to_thread`) and keep provider types inside its module.
2. Raise on failure, so the outbox retries. Raise `EffectGivenUpError` when asking again cannot help.
3. Send once per `idempotency_key`. Resend does this itself. Cloudflare does not, so its adapter claims the key first, and gives up on an email whose answer was lost: it may have gone out.
4. Implement `forget`: erasing an account asks every configured provider to delete what it keeps of the address (its suppression entry, and any claim of ours on the emails sent).
5. Add it to `EmailProviderName` (`app/constants/email.py`) and `_PROVIDER_FACTORIES` (`providers/__init__.py`), and its credentials to `app/config/settings.py` as optional fields.
6. Set `EMAIL_PROVIDER=<name>`.

## Adding a new email type

1. Add a Jinja2 template to `app/templates/`.
2. Add a sender function to `senders.py`: render via `render_email_template()`, build an `EmailMessage` with a sender constant from `app/constants/email.py`, and `await send_email(...)`.
3. Export it from `__init__.py` and import it from `app.services.email` at the call site.

`send_email()` tags every link to the web app and heygaia.link with the email's kind (`visit_tags.py`). PostHog then has `platform_email:sent` and `platform_email:visited` for each kind.

## Error semantics

- `send_email()` raises only when the email could not be stored. What the provider says afterwards is on the outbox row.
- `send_email()` drops recipients on reserved top-level domains (`.local`, `.test`): nobody can receive there, and each bounce costs the sending domain its reputation.
- `add_marketing_contact()` records a failure and re-raises. The audience lives in Resend whichever provider sends; without `RESEND_AUDIENCE_ID` it logs and skips. `remove_marketing_contact()` takes an erased user out of it, and raises when they stay.
- `forget_recipient()` raises when a provider keeps something it could delete. The provider's own log of sent mail cannot be deleted; it expires on the provider's schedule.
- Senders contain no business policy beyond composing the email — e.g. the inactive-user throttle (7/14-day rules) lives with its caller in `app/workers/tasks/user_tasks.py`.
