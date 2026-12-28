---
name: gmail-draft-send
description: Write, draft and send Gmail emails. Send when the user asked to send, draft when they asked for a draft.
target: gmail_agent
---

# Gmail Draft & Send

## When to Use
- User wants to send an email
- User wants to compose a new email
- User asks to email someone
- User wants to follow up on previous conversation

## Tools

### GMAIL_CREATE_EMAIL_DRAFT
Create a new email draft.

**Required parameters:**
- `recipient_email`: Recipient email address(es)
- `subject`: Email subject line
- `body`: Email body content

**Optional parameters:**
- `cc`: CC recipients
- `bcc`: BCC recipients
- `thread_id`: Reply within existing thread
- `attachments`: Files to attach (see below)

**Attachments:**
- `attachments` is a list. Each item references ONE file by EITHER `workspace_path` (a file in the current session workspace, e.g. one the user uploaded or that a tool saved there) OR `url` (a fetchable link). Optionally add `name` to set the attachment filename.
- To attach a **Google Drive** file: `activate_integration("googledrive")`, find and download it with `GOOGLEDRIVE_DOWNLOAD_FILE` via `execute`, then pass the download URL it returns as the attachment's `url`.
- Example: `attachments: [{ "workspace_path": "sessions/<conv>/uploads/report.pdf" }, { "url": "<drive download url>", "name": "Deck.pdf" }]`.
- Keep the total message under 25 MB. If a file cannot be read or uploaded, the draft is NOT created and you get an error. Surface it to the user instead of pretending the draft was made.

**Body formatting:**
- Write the body as Markdown. The backend converts it to HTML before Gmail sends, so `**bold**`, `### headings`, `- lists`, and `[links](url)` all render correctly in the recipient's inbox.
- Draft beautiful, readable emails: short paragraphs, blank lines between sections, meaningful subject lines.
- Do not emit raw HTML (`<p>`, `<div>`, etc.): write Markdown and let the pipeline handle it.

**Signature:**
- Use the user's proper name from context (`User Name:`) in the sign-off.
- Default sign-off: "Best regards," then the user's name.

### GMAIL_SEND_DRAFT
Send an already-created draft.

**Required parameters:**
- `draft_id`: The ID from GMAIL_CREATE_EMAIL_DRAFT response

### GMAIL_DELETE_DRAFT
Delete a draft. Gmail has no in-place draft edit, so this is how you remove a
superseded draft before creating the revised one. Deletion is permanent.

**Required parameters:**
- `draft_id`: The ID of the draft to delete (from the GMAIL_CREATE_EMAIL_DRAFT response)

### GMAIL_FETCH_MESSAGES
Search existing emails before composing.

**Useful for:**
- Finding context for follow-up emails
- Getting email addresses of recipients
- Checking previous correspondence

## Workflow

### Step 1: Check Context (Optional but Recommended)
Before composing, consider:
- Search for previous emails with this person
- Look for relevant context to include
- Check if there's an existing thread

### Step 2: Do the One That Was Asked
- **Asked to send** ("send", "mail him", "reply to her"): call the send with the finished
  email: `GMAIL_SEND_EMAIL`, or `GMAIL_REPLY_TO_THREAD` in a thread. Never save a draft
  first and never stop at one. When the user's approval is needed, the send itself shows
  them the whole email.
- **Asked for a draft**, or to see it first: `GMAIL_CREATE_EMAIL_DRAFT`, then stop.
- **A draft is already saved** and they want it sent: `GMAIL_SEND_DRAFT` with its `draft_id`.

What the user says is true goes in the email as they said it, never hedged. Before sending a
claim about money, a date or an account, search the newest mail on it once. If something recent
says the opposite, ask them once, naming it; once they say go ahead, send. An older "in progress"
is not the opposite: their word is newer.

**Draft creation response includes:**
- `draft_id`: Needed for sending
- `thread_id`: If replying to thread

Creating the draft is what shows it to the user, so never write the email out again
in a message or in your report.

### Step 3: Handle Change Requests
Gmail drafts cannot be edited in place. When the user wants changes to an
existing draft, replace it, don't add another:
1. Delete the current draft with `GMAIL_DELETE_DRAFT` (pass its `draft_id`).
2. Create the revised draft via `GMAIL_CREATE_EMAIL_DRAFT`.
3. If the user asked to send it, send the revised email directly instead of saving a new draft.

Never skip the delete. Creating a new draft without removing the old one leaves
duplicate drafts piling up in the user's Gmail Drafts folder. Keep exactly one
live draft per email at a time.

## Important Rules
1. **Verify recipients** - Check email addresses are correct
2. **Handle errors gracefully** - If send fails, explain and offer retry
3. **Check before replying** - Search for context when replying to threads
4. **One live draft per email** - To revise, delete the old draft (GMAIL_DELETE_DRAFT with its draft_id) before creating the new one; never leave stale drafts behind

## Writing Style
- If the user context includes a **Learned Writing Style** section, use it as the primary guide for tone, voice, and phrasing when composing the email body.
- Match the style profile description (formality, length, greeting/sign-off patterns).
- Use the reference snippets as examples of how the user naturally writes.
- The user-selected writing style (e.g. "Formal", "Casual") from the UI takes precedence if it conflicts with the learned style.

## Tips
- Use clear, concise subject lines
- Keep body focused and actionable
- Use paragraphs for readability
- Include relevant context from previous emails
- Be professional but friendly in tone
