import {
  Box,
  Button,
  Chip,
  Collapse,
  EmailBody,
  Field,
  FormSheet,
  LinkButton,
  Press,
  ScrollShadow,
  Separator,
  Text,
  toneVariants,
} from "@card-kit";
import { mailApi, toast } from "@card-kit/app";
import {
  AttachmentIcon,
  Cancel01Icon,
  PencilEdit01Icon,
  PlusSignIcon,
} from "@icons";
import { useState } from "react";
import { z } from "zod";
import type {
  AttachmentDisplay,
  EmailComposeCard as EmailComposeData,
} from "../api/generated";
import { ChevronRight, Gmail } from "./brand-icons";
import { fieldErrors } from "./field-errors";
import {
  RECIPIENT_FIELDS,
  type RecipientField,
  type RecipientMap,
  useRecipientSelection,
} from "./useRecipientSelection";

// The server sends lists; a card stored before it did can still hold one bare address.
const addressList = (addresses: string[] | string | null): string[] =>
  typeof addresses === "string" ? [addresses] : (addresses ?? []);

// Email validation schema
const emailComposeSchema = z.object({
  to: z
    .array(z.email("Invalid email address"))
    .min(1, "At least one recipient is required"),
  subject: z
    .string()
    .min(1, "Subject is required")
    .max(200, "Subject must be under 200 characters"),
  body: z
    .string()
    .min(1, "Email body is required")
    .max(10000, "Email body must be under 10,000 characters"),
});

interface EmailComposeCardProps {
  emailData: EmailComposeData;
}

/**
 * Card header with status chip — toggles the card open/collapsed.
 */
function ComposeHeader({
  isDraft,
  hasThread,
  isCollapsed,
  onToggle,
}: Readonly<{
  isDraft: boolean;
  hasThread: boolean;
  isCollapsed: boolean;
  onToggle: () => void;
}>) {
  return (
    <Button
      fullWidth
      variant="ghost"
      onPress={onToggle}
      aria-expanded={!isCollapsed}
      className="h-auto justify-between px-6 pt-4 pb-3"
    >
      <Box className="flex flex-row items-center gap-2">
        <Gmail width={18} height={18} />
        <Text className="text-sm font-medium">
          {isDraft ? "Email Draft" : "Compose Email"}
        </Text>
        {hasThread && (
          <Chip size="sm" variant="soft" color="accent">
            Reply
          </Chip>
        )}
      </Box>
      <ChevronRight
        className={`h-4 w-4 text-zinc-400 transition-transform ${
          isCollapsed ? "rotate-0" : "rotate-90"
        }`}
      />
    </Button>
  );
}

function EmailBodyPreview({
  html,
  isLocked,
  onEdit,
}: Readonly<{
  html: string;
  isLocked: boolean;
  onEdit: () => void;
}>) {
  return (
    <ScrollShadow
      className={toneVariants({
        tone: "bright",
        className:
          "relative z-1 max-h-46 overflow-y-auto text-sm leading-relaxed",
      })}
    >
      {!isLocked && (
        <Box className="absolute top-0 right-0 z-2 flex w-full justify-end">
          <Button
            aria-label="Edit"
            variant="ghost"
            size="sm"
            isIconOnly
            onPress={onEdit}
          >
            <PencilEdit01Icon className="h-5 w-5 text-zinc-500" />
          </Button>
        </Box>
      )}
      <Box className="pb-5">
        <EmailBody html={html} />
      </Box>
    </ScrollShadow>
  );
}

/**
 * Read-only chips listing the email's attachments (filename + type icon).
 */
function AttachmentsRow({
  attachments,
}: Readonly<{ attachments: AttachmentDisplay[] }>) {
  return (
    <Box className="flex flex-wrap gap-2 pt-1">
      {attachments.map((attachment) => (
        <Chip
          key={`${attachment.name}-${attachment.mimetype}`}
          size="sm"
          variant="soft"
          className={toneVariants({
            tone: "bright",
            className: "max-w-full text-xs",
          })}
        >
          <AttachmentIcon className="h-3.5 w-3.5 text-zinc-400" />
          <Chip.Label className="truncate">{attachment.name}</Chip.Label>
        </Chip>
      ))}
    </Box>
  );
}

/**
 * Recipient rows, subject summary and body preview of an expanded compose card.
 */
function ComposeFields({
  recipients,
  onEditField,
  subject,
  body,
  attachments,
  isLocked,
  onEdit,
}: Readonly<{
  recipients: RecipientMap;
  onEditField: (field: RecipientField) => void;
  subject: string | null;
  body: string | null;
  attachments?: AttachmentDisplay[];
  isLocked: boolean;
  onEdit: () => void;
}>) {
  return (
    <Box className="flex flex-col gap-1 px-6">
      {RECIPIENT_FIELDS.map(({ field, label, addLabel }) => (
        <Box key={field}>
          <RecipientRow
            label={label}
            addLabel={addLabel}
            emails={recipients[field]}
            isLocked={isLocked}
            onEdit={() => onEditField(field)}
          />
          <Separator className="my-1.5 bg-zinc-700" />
        </Box>
      ))}
      <Box className="flex w-full items-center justify-between text-sm text-gray-400">
        <Box className="flex items-center gap-2">
          <Text>Subject:</Text>
          <Text className="font-medium text-gray-200">{subject}</Text>
        </Box>

        {!isLocked && (
          <Button
            aria-label="Edit"
            variant="ghost"
            size="sm"
            isIconOnly
            onPress={onEdit}
          >
            <PencilEdit01Icon className="h-5 w-5 text-zinc-500" />
          </Button>
        )}
      </Box>
      <Separator className="my-1.5 bg-zinc-700" />

      <EmailBodyPreview html={body ?? ""} isLocked={isLocked} onEdit={onEdit} />

      {attachments && attachments.length > 0 && (
        <AttachmentsRow attachments={attachments} />
      )}
    </Box>
  );
}

function RecipientRow({
  label,
  addLabel,
  emails,
  isLocked,
  onEdit,
}: Readonly<{
  label: string;
  addLabel: string;
  emails: string[];
  isLocked: boolean;
  onEdit: () => void;
}>) {
  return (
    <Box className="flex items-center gap-2 text-sm text-zinc-400">
      <Text>{label}:</Text>
      <Box className="flex min-w-0 flex-1 items-center justify-between font-medium text-zinc-200">
        {emails.join(", ") || ""}
        {!isLocked && (
          <Button
            aria-label={emails.length !== 0 ? "Edit recipients" : undefined}
            size="sm"
            onPress={onEdit}
            variant={emails.length === 0 ? "tertiary" : "ghost"}
            isIconOnly={emails.length !== 0}
          >
            {emails.length !== 0 && (
              <PencilEdit01Icon className="h-5 w-5 text-zinc-500" />
            )}
            {emails.length === 0 ? addLabel : ``}
          </Button>
        )}
      </Box>
    </Box>
  );
}

interface EditEmailSheetProps {
  isOpen: boolean;
  onClose: () => void;
  onSave: (draft: { subject: string; body: string }) => void;
  initialData: EmailComposeData;
  errors: Record<string, string>;
}

/** Remounted (by key) each time it opens, so its draft starts from the current email. */
function EditEmailSheet({
  isOpen,
  onClose,
  onSave,
  initialData,
  errors,
}: Readonly<EditEmailSheetProps>) {
  const [draft, setDraft] = useState({
    subject: initialData.subject ?? "",
    body: initialData.body ?? "",
  });

  return (
    <FormSheet
      title="Edit Email"
      isOpen={isOpen}
      onClose={onClose}
      onSave={() => onSave(draft)}
      saveLabel="Save"
    >
      <Field
        label="Subject"
        placeholder="Subject"
        value={draft.subject}
        onChange={(subject) => setDraft((prev) => ({ ...prev, subject }))}
        error={errors.subject}
      />
      <Field
        label="Message"
        placeholder="Your message"
        value={draft.body}
        onChange={(body) => setDraft((prev) => ({ ...prev, body }))}
        error={errors.body}
        isMultiline
      />
    </FormSheet>
  );
}

function RecipientSheet({
  selection,
}: Readonly<{
  selection: ReturnType<typeof useRecipientSelection>;
}>) {
  const { activeFieldConfig, activeSuggestions, draftEmails } = selection;

  const toggle = (email: string) =>
    selection.setDraftEmails((prev) =>
      prev.includes(email)
        ? prev.filter((other) => other !== email)
        : [...prev, email],
    );

  const drafted = new Set(draftEmails);
  return (
    <FormSheet
      title={activeFieldConfig ? `${activeFieldConfig.label} recipients` : ""}
      isOpen={selection.activeField !== null}
      onClose={selection.closeField}
      onSave={selection.commitDraft}
      saveLabel={`Done (${draftEmails.length})`}
    >
      {activeSuggestions.length > 0 && (
        <Box className="flex flex-wrap gap-2">
          {activeSuggestions.map((email) => {
            const isSelected = drafted.has(email);
            return (
              <Press key={email} onPress={() => toggle(email)}>
                <Chip
                  size="sm"
                  variant="soft"
                  color={isSelected ? "accent" : "default"}
                  className="text-xs"
                >
                  {isSelected && <Cancel01Icon className="h-3 w-3" />}
                  <Chip.Label>{email}</Chip.Label>
                </Chip>
              </Press>
            );
          })}
        </Box>
      )}
      <Box className="flex items-start gap-2">
        <Field
          label="Email"
          placeholder="Add email..."
          value={selection.customEmailInput}
          onChange={(value) => {
            selection.setCustomEmailInput(value);
            selection.setCustomEmailError("");
          }}
          error={selection.customEmailError}
          onSubmit={selection.addCustomEmail}
          className="flex-1"
        />
        <Button
          aria-label="Add email"
          onPress={selection.addCustomEmail}
          isIconOnly
        >
          <PlusSignIcon className="h-4 w-4" />
        </Button>
      </Box>
    </FormSheet>
  );
}

export function EmailComposeCard({
  emailData,
}: Readonly<EmailComposeCardProps>) {
  const [isEditModalOpen, setIsEditModalOpen] = useState(false);
  // Card starts expanded; users can collapse it to a compact header.
  const [isCollapsed, setIsCollapsed] = useState(false);
  const [isSending, setIsSending] = useState(false);
  const [errors, setErrors] = useState<Record<string, string>>({});
  // Bumped every time the edit modal opens so it remounts with a fresh draft.
  const [editSession, setEditSession] = useState(0);
  // Subject/body edits committed from the edit modal; null until first save.
  const [savedEdits, setSavedEdits] = useState<{
    subject: string;
    body: string;
  } | null>(null);

  // Subject/body follow the agent-resolved data until the user saves an edit.
  const editData: EmailComposeData = savedEdits
    ? { ...emailData, ...savedEdits }
    : emailData;

  // A card carrying a draft id is sent as that stored draft, verbatim — the only
  // path that keeps its attachments (an edited copy would drop them). Offering
  // edits it can't apply would be a lie, so the card renders read-only.
  const isLocked = !!emailData.draft_id;

  const recipientSelection = useRecipientSelection({
    to: emailData.to,
    cc: addressList(emailData.cc),
    bcc: addressList(emailData.bcc),
    isSettled: isLocked,
  });
  const { recipients } = recipientSelection;

  const isValid = (data: Pick<EmailComposeData, "subject" | "body">) => {
    const found = fieldErrors(emailComposeSchema, {
      to: recipients.to,
      subject: data.subject,
      body: data.body,
    });
    setErrors(found);
    if (Object.keys(found).length === 0) return true;
    toast.error("Please fix the validation errors");
    return false;
  };

  const handleSend = async () => {
    if (recipients.to.length === 0) {
      toast.error("Please select at least one recipient");
      return;
    }

    if (!isValid(editData)) return;

    setIsSending(true);
    try {
      // Check if this is a draft (has draft_id) or needs to be sent directly
      if (emailData.draft_id) {
        // Send existing draft
        const result = await mailApi.sendDraft(emailData.draft_id);
        if (result.successful) {
          toast.success("Draft sent successfully!");
        } else {
          toast.error("Failed to send draft");
        }
      } else {
        // Send email directly (existing logic)
        await mailApi.sendEmail({
          to: recipients.to.join(", "),
          subject: editData.subject ?? "",
          body: editData.body ?? "",
          cc: recipients.cc.length > 0 ? recipients.cc.join(", ") : undefined,
          bcc:
            recipients.bcc.length > 0 ? recipients.bcc.join(", ") : undefined,
          thread_id: emailData.thread_id ?? undefined,
        });
      }
    } catch (error) {
      console.error("Error sending email:", error);
      toast.error("Failed to send email");
    } finally {
      setIsSending(false);
    }
  };

  const handleSave = (draft: { subject: string; body: string }) => {
    if (!isValid(draft)) return;

    setSavedEdits(draft);
    setIsEditModalOpen(false);
    toast.success("Email updated successfully!");
  };

  const handleEditClick = () => {
    setErrors({});
    setEditSession((session) => session + 1);
    setIsEditModalOpen(true);
  };

  return (
    <>
      {/* Main Email Card */}
      <Box className="w-full max-w-xl overflow-hidden rounded-3xl bg-zinc-800">
        <ComposeHeader
          isDraft={isLocked}
          hasThread={!!emailData.thread_id}
          isCollapsed={isCollapsed}
          onToggle={() => setIsCollapsed((prev) => !prev)}
        />

        <Collapse isOpen={!isCollapsed}>
          <ComposeFields
            recipients={recipients}
            onEditField={recipientSelection.openField}
            subject={editData.subject}
            body={editData.body}
            attachments={editData.attachments}
            isLocked={isLocked}
            onEdit={handleEditClick}
          />
          <Box className="flex justify-end gap-2 px-6 pb-5">
            {emailData.open_url && (
              <LinkButton
                href={emailData.open_url}
                variant="secondary"
                shape="pill"
              >
                Open in Gmail
              </LinkButton>
            )}
            <Button
              shape="pill"
              onPress={handleSend}
              isPending={isSending}
              isDisabled={recipients.to.length === 0}
              className="font-medium"
              variant="primary"
            >
              {isSending
                ? "Sending..."
                : emailData.draft_id
                  ? "Send Draft"
                  : "Send"}
            </Button>
          </Box>
        </Collapse>
      </Box>

      {/* Keyed by session so the draft re-seeds from the current data on open */}
      <EditEmailSheet
        key={editSession}
        isOpen={isEditModalOpen}
        onClose={() => setIsEditModalOpen(false)}
        onSave={handleSave}
        initialData={editData}
        errors={errors}
      />

      <RecipientSheet selection={recipientSelection} />
    </>
  );
}
