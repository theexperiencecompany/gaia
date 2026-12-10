"use client";

import {
  Chip,
  FieldError,
  Input,
  Label,
  Modal,
  ScrollShadow,
  TextArea,
  TextField,
} from "@heroui/react";
import {
  AttachmentIcon,
  Cancel01Icon,
  PencilEdit01Icon,
  PlusSignIcon,
} from "@icons";
import { AnimatePresence } from "motion/react";
import * as m from "motion/react-m";
import type React from "react";
import { useEffect, useRef, useState } from "react";
import { z } from "zod";
import {
  inputVariants,
  modalVariants,
} from "@/components/shared/controlVariants";
import { fieldVariants } from "@/components/shared/fieldVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { ChevronRight, Gmail } from "@/components/shared/icons";
import { toneVariants } from "@/components/shared/tone";
import { Separator } from "@/components/ui/separator";
import { mailApi } from "@/features/mail/api/mailApi";
import {
  RECIPIENT_FIELDS,
  type RecipientField,
  type RecipientMap,
  useRecipientSelection,
} from "@/features/mail/hooks/useRecipientSelection";
import { sanitizeEmailHtml } from "@/features/mail/utils/sanitizeEmailHtml";
import { toast } from "@/lib/toast";
import type {
  EmailAttachmentMeta,
  EmailComposeData,
} from "@/types/features/mailTypes";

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

function HtmlEmailBody({ html }: { html: string }) {
  const hostRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!hostRef.current) return;
    const shadowRoot =
      hostRef.current.shadowRoot ||
      hostRef.current.attachShadow({ mode: "open" });
    shadowRoot.innerHTML = "";
    const wrapper = document.createElement("div");
    wrapper.style.font = "inherit";
    wrapper.style.color = "inherit";
    wrapper.style.lineHeight = "1.5";
    wrapper.innerHTML = sanitizeEmailHtml(html);
    shadowRoot.appendChild(wrapper);
  }, [html]);

  return <div ref={hostRef} />;
}

/** `chat` is the card in a conversation; `page` is the card as the body of a page that already carries its own title. */
type EmailComposeLayout = "chat" | "page";

interface EmailComposeCardProps {
  emailData: EmailComposeData;
  onSent?: () => void;
  layout?: EmailComposeLayout;
}

/**
 * Card header with status chip — toggles the card open/collapsed.
 */
function ComposeHeader({
  isDraft,
  hasThread,
  isCollapsed,
  onToggle,
}: {
  isDraft: boolean;
  hasThread: boolean;
  isCollapsed: boolean;
  onToggle: () => void;
}) {
  return (
    <GaiaButton
      fullWidth
      variant="ghost"
      onPress={onToggle}
      aria-expanded={!isCollapsed}
      className="h-auto justify-between px-6 pt-4 pb-3"
    >
      <span className="flex flex-row items-center gap-2">
        <Gmail width={18} height={18} />
        <span className="text-sm font-medium">
          {isDraft ? "Email Draft" : "Compose Email"}
        </span>
        {hasThread && (
          <Chip size="sm" variant="soft" color="accent">
            Reply
          </Chip>
        )}
      </span>
      <ChevronRight
        className={`h-4 w-4 text-zinc-400 transition-transform ${
          isCollapsed ? "rotate-0" : "rotate-90"
        }`}
      />
    </GaiaButton>
  );
}

function EmailBodyPreview({
  html,
  isLocked,
  layout,
  onEdit,
}: {
  html: string;
  isLocked: boolean;
  layout: EmailComposeLayout;
  onEdit: () => void;
}) {
  return (
    <ScrollShadow
      className={toneVariants({
        tone: "bright",
        className:
          layout === "chat"
            ? "relative z-1 max-h-46 overflow-y-auto text-sm leading-relaxed"
            : "relative z-1 text-sm leading-relaxed",
      })}
    >
      {!isLocked && (
        <div className="absolute top-0 right-0 z-2 flex w-full justify-end">
          <GaiaButton
            aria-label="Edit"
            variant="ghost"
            size="sm"
            isIconOnly
            onPress={onEdit}
          >
            <PencilEdit01Icon className="h-5 w-5 text-zinc-500" />
          </GaiaButton>
        </div>
      )}
      <div className="pb-5">
        <HtmlEmailBody html={html} />
      </div>
    </ScrollShadow>
  );
}

/**
 * Read-only chips listing the email's attachments (filename + type icon).
 */
function AttachmentsRow({
  attachments,
}: {
  attachments: EmailAttachmentMeta[];
}) {
  return (
    <div className="flex flex-wrap gap-2 pt-1">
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
    </div>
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
  layout,
  onEdit,
}: {
  recipients: RecipientMap;
  onEditField: (field: RecipientField) => void;
  subject: string | null;
  body: string | null;
  attachments?: EmailAttachmentMeta[];
  isLocked: boolean;
  layout: EmailComposeLayout;
  onEdit: () => void;
}) {
  const [copyRevealed, setCopyRevealed] = useState(false);
  const fields = RECIPIENT_FIELDS.filter(
    ({ field }) =>
      layout === "chat" ||
      field === "to" ||
      copyRevealed ||
      recipients[field].length > 0,
  );
  const canRevealCopy = !isLocked && fields.length < RECIPIENT_FIELDS.length;

  return (
    <div
      className={`flex flex-col gap-1 px-6 ${layout === "page" ? "pt-5" : ""}`}
    >
      {fields.map(({ field, label, addLabel }) => (
        <div key={field}>
          <RecipientRow
            label={label}
            addLabel={addLabel}
            emails={recipients[field]}
            isLocked={isLocked}
            onEdit={() => onEditField(field)}
          />
          <Separator className="my-1.5 bg-zinc-700" />
        </div>
      ))}
      {canRevealCopy && (
        <GaiaButton
          size="sm"
          variant="ghost"
          tone="faint"
          inset="none"
          className="self-start"
          onPress={() => setCopyRevealed(true)}
        >
          Add Cc/Bcc
        </GaiaButton>
      )}
      <div className="flex w-full items-center justify-between text-sm text-gray-400">
        <div className="flex items-center gap-2">
          <span>Subject:</span>
          <span className="font-medium text-gray-200">{subject}</span>
        </div>

        {!isLocked && (
          <GaiaButton
            aria-label="Edit"
            variant="ghost"
            size="sm"
            isIconOnly
            onPress={onEdit}
          >
            <PencilEdit01Icon className="h-5 w-5 text-zinc-500" />
          </GaiaButton>
        )}
      </div>
      <Separator className="my-1.5 bg-zinc-700" />

      <EmailBodyPreview
        html={body ?? ""}
        isLocked={isLocked}
        layout={layout}
        onEdit={onEdit}
      />

      {attachments && attachments.length > 0 && (
        <AttachmentsRow attachments={attachments} />
      )}
    </div>
  );
}

function RecipientRow({
  label,
  addLabel,
  emails,
  isLocked,
  onEdit,
}: {
  label: string;
  addLabel: string;
  emails: string[];
  isLocked: boolean;
  onEdit: () => void;
}) {
  return (
    <div className="flex items-center gap-2 text-sm text-zinc-400">
      <span>{label}:</span>
      <span className="flex w-full items-center justify-between font-medium text-zinc-200">
        {emails.join(", ") || ""}
        {!isLocked && (
          <GaiaButton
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
          </GaiaButton>
        )}
      </span>
    </div>
  );
}

function EditEmailModal({
  isOpen,
  onClose,
  onSave,
  initialData,
  errors,
}: {
  isOpen: boolean;
  onClose: () => void;
  onSave: (draft: { subject: string; body: string }) => void;
  initialData: EmailComposeData;
  errors: Record<string, string>;
}) {
  // Seeded from the current data at mount; the parent remounts this modal
  // (keyed by an edit session counter) each time it opens.
  const [draft, setDraft] = useState({
    subject: initialData.subject ?? "",
    body: initialData.body ?? "",
  });

  return (
    <Modal>
      <Modal.Backdrop
        isOpen={isOpen}
        onOpenChange={(nextOpen) => {
          if (!nextOpen) onClose();
        }}
      >
        <Modal.Container>
          <Modal.Dialog
            className={modalVariants({
              size: "2xl",
              className: "w-full max-w-md",
            })}
          >
            <Modal.CloseTrigger aria-label="Close" />
            <Modal.Body>
              <div className="pt-2 text-sm font-medium">Edit Email</div>
              {/* Subject Field */}
              <div className="mb-1">
                <TextField
                  className={fieldVariants({
                    labelPlacement: "inside",
                    className: inputVariants({ size: "sm" }),
                  })}
                  value={draft.subject}
                  onChange={(value) =>
                    setDraft((d) => ({ ...d, subject: value }))
                  }
                  isInvalid={!!errors.subject}
                >
                  <Label>Subject</Label>
                  <Input placeholder="Subject" />
                  <FieldError>{errors.subject}</FieldError>
                </TextField>
              </div>
              {/* Body Field */}
              <div>
                <TextField
                  className={fieldVariants({
                    labelPlacement: "inside",
                    className: inputVariants({ size: "sm" }),
                  })}
                  value={draft.body}
                  onChange={(value) => setDraft((d) => ({ ...d, body: value }))}
                  isInvalid={!!errors.body}
                >
                  <Label>Message</Label>
                  <TextArea
                    placeholder="Your message"
                    rows={5}
                    className="field-sizing-content max-h-[calc(10rem+var(--gaia-field-inside-textarea-padding-top)+var(--gaia-field-inside-textarea-padding-bottom))] text-sm"
                  />
                  <FieldError>{errors.body}</FieldError>
                </TextField>
              </div>
              {/* Action Buttons */}
              <div className="mt-4 flex justify-end gap-2">
                <GaiaButton
                  variant="ghost"
                  tone="dim"
                  inset="tight"
                  size="sm"
                  onPress={onClose}
                  className="h-7 text-xs"
                >
                  Cancel
                </GaiaButton>
                <GaiaButton
                  size="sm"
                  onPress={() => onSave(draft)}
                  className="h-7 text-xs font-medium"
                  variant="primary"
                >
                  Save
                </GaiaButton>
              </div>
            </Modal.Body>
          </Modal.Dialog>
        </Modal.Container>
      </Modal.Backdrop>
    </Modal>
  );
}

function RecipientSelectionModal({
  isOpen,
  onClose,
  onConfirm,
  title,
  suggestions,
  selectedEmails,
  setSelectedEmails,
  customEmailInput,
  setCustomEmailInput,
  customEmailError,
  setCustomEmailError,
  handleAddCustomEmail,
}: {
  isOpen: boolean;
  onClose: () => void;
  onConfirm: () => void;
  title: string;
  suggestions: string[];
  selectedEmails: string[];
  setSelectedEmails: React.Dispatch<React.SetStateAction<string[]>>;
  customEmailInput: string;
  setCustomEmailInput: React.Dispatch<React.SetStateAction<string>>;
  customEmailError: string;
  setCustomEmailError: React.Dispatch<React.SetStateAction<string>>;
  handleAddCustomEmail: () => void;
}) {
  const selectedSet = new Set(selectedEmails);

  const handleSuggestionToggle = (email: string) => {
    setSelectedEmails((prev) => {
      if (prev.includes(email)) {
        // Remove from selected
        return prev.filter((e) => e !== email);
      } else {
        // Add to selected
        return [...prev, email];
      }
    });
  };

  const handleCustomEmailKeyDown = (e: React.KeyboardEvent) => {
    // Bail on IME composition so Enter confirming a candidate doesn't submit.
    if (e.nativeEvent.isComposing) return;
    if (e.key === "Enter") {
      e.preventDefault();
      handleAddCustomEmail();
    }
  };

  return (
    <Modal>
      <Modal.Backdrop
        isOpen={isOpen}
        onOpenChange={(nextOpen) => {
          if (!nextOpen) onClose();
        }}
      >
        <Modal.Container size="sm">
          <Modal.Dialog>
            <Modal.Body>
              <div className="pt-2 text-sm font-medium">{title}</div>

              {/* Suggestions */}
              {suggestions.length > 0 && (
                <div className="flex flex-wrap gap-2">
                  {suggestions.map((email) => (
                    <Chip
                      key={email}
                      size="sm"
                      variant="soft"
                      color={selectedSet.has(email) ? "accent" : "default"}
                      className="cursor-pointer text-xs"
                      onClick={() => handleSuggestionToggle(email)}
                    >
                      {selectedSet.has(email) && (
                        <Cancel01Icon className="h-3 w-3" />
                      )}
                      <Chip.Label>{email}</Chip.Label>
                    </Chip>
                  ))}
                </div>
              )}

              {suggestions.length > 0 && (
                <Separator className="my-2 bg-zinc-700" />
              )}

              <div className="flex gap-2">
                <TextField
                  className={inputVariants({ size: "sm" })}
                  value={customEmailInput}
                  onChange={(value) => {
                    setCustomEmailInput(value);
                    setCustomEmailError("");
                  }}
                  isInvalid={!!customEmailError}
                >
                  <Input
                    placeholder="Add email..."
                    onKeyDown={handleCustomEmailKeyDown}
                  />
                  <FieldError>{customEmailError}</FieldError>
                </TextField>
                <GaiaButton
                  aria-label="Add email"
                  size="sm"
                  onPress={handleAddCustomEmail}
                  isIconOnly
                  variant="primary"
                >
                  <PlusSignIcon className="h-4 w-4" />
                </GaiaButton>
              </div>

              {/* Action Buttons */}
              <div className="mt-4 flex justify-end gap-2">
                <GaiaButton variant="ghost" size="sm" onPress={onClose}>
                  Cancel
                </GaiaButton>
                <GaiaButton size="sm" onPress={onConfirm} variant="primary">
                  Done ({selectedEmails.length})
                </GaiaButton>
              </div>
            </Modal.Body>
          </Modal.Dialog>
        </Modal.Container>
      </Modal.Backdrop>
    </Modal>
  );
}

export default function EmailComposeCard({
  emailData,
  onSent,
  layout = "chat",
}: EmailComposeCardProps) {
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

  const validateForm = (data: Pick<EmailComposeData, "subject" | "body">) => {
    try {
      const valid = emailComposeSchema.parse({
        to: recipients.to,
        subject: data.subject,
        body: data.body,
      });

      setErrors({});
      return valid;
    } catch (error) {
      if (error instanceof z.ZodError) {
        const newErrors: Record<string, string> = {};
        error.issues.forEach((err) => {
          if (err.path[0]) {
            newErrors[err.path[0].toString()] = err.message;
          }
        });
        setErrors(newErrors);
      }
      return null;
    }
  };

  const handleSend = async () => {
    if (recipients.to.length === 0) {
      toast.error("Please select at least one recipient");
      return;
    }

    const valid = validateForm({
      subject: editData.subject,
      body: editData.body,
    });
    if (!valid) {
      toast.error("Please fix the validation errors");
      return;
    }

    setIsSending(true);
    try {
      // Check if this is a draft (has draft_id) or needs to be sent directly
      if (emailData.draft_id) {
        // Send existing draft
        const result = await mailApi.sendDraft(emailData.draft_id);
        if (result.successful) {
          toast.success("Draft sent successfully!");
          onSent?.();
        } else {
          toast.error("Failed to send draft");
        }
      } else {
        // Send email directly (existing logic)
        await mailApi.sendEmail({
          to: recipients.to.join(", "),
          subject: valid.subject,
          body: valid.body,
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
    if (!validateForm(draft)) {
      toast.error("Please fix the validation errors");
      return;
    }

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
      <div className="w-full max-w-xl overflow-hidden rounded-3xl bg-zinc-800">
        {layout === "chat" && (
          <ComposeHeader
            isDraft={isLocked}
            hasThread={!!emailData.thread_id}
            isCollapsed={isCollapsed}
            onToggle={() => setIsCollapsed((prev) => !prev)}
          />
        )}

        <AnimatePresence initial={false}>
          {!isCollapsed && (
            <m.div
              key="compose-body"
              layout
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              transition={{ duration: 0.2, ease: "easeInOut" }}
              className="overflow-hidden"
            >
              <ComposeFields
                recipients={recipients}
                onEditField={recipientSelection.openField}
                subject={editData.subject}
                body={editData.body}
                attachments={editData.attachments}
                isLocked={isLocked}
                layout={layout}
                onEdit={handleEditClick}
              />
              <div
                className={`flex justify-end px-6 pb-5 ${layout === "page" ? "pt-4" : ""}`}
              >
                <GaiaButton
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
                </GaiaButton>
              </div>
            </m.div>
          )}
        </AnimatePresence>
      </div>

      {/* Keyed by session so the draft re-seeds from the current data on open */}
      <EditEmailModal
        key={editSession}
        isOpen={isEditModalOpen}
        onClose={() => setIsEditModalOpen(false)}
        onSave={handleSave}
        initialData={editData}
        errors={errors}
      />

      <RecipientSelectionModal
        isOpen={recipientSelection.activeField !== null}
        onClose={recipientSelection.closeField}
        onConfirm={recipientSelection.commitDraft}
        title={
          recipientSelection.activeFieldConfig
            ? `${recipientSelection.activeFieldConfig.label} recipients`
            : ""
        }
        suggestions={recipientSelection.activeSuggestions}
        selectedEmails={recipientSelection.draftEmails}
        setSelectedEmails={recipientSelection.setDraftEmails}
        customEmailInput={recipientSelection.customEmailInput}
        setCustomEmailInput={recipientSelection.setCustomEmailInput}
        customEmailError={recipientSelection.customEmailError}
        setCustomEmailError={recipientSelection.setCustomEmailError}
        handleAddCustomEmail={recipientSelection.addCustomEmail}
      />
    </>
  );
}
