import {
  Box,
  Button,
  Chip,
  Field,
  FormSheet,
  ScrollShadow,
  Separator,
  Text,
  toneVariants,
} from "@card-kit";
import { supportApi, toast } from "@card-kit/app";
import { Comment01Icon, HelpCircleIcon, PencilEdit01Icon } from "@icons";
import { useState } from "react";
import { z } from "zod";
import type { SupportTicketDraft } from "../api/generated";
import { fieldErrors } from "./field-errors";

const supportTicketSchema = z.object({
  type: z.enum(["support", "feature"], {
    error: "Support type is required",
  }),
  title: z
    .string()
    .min(1, "Title is required")
    .max(200, "Title must be under 200 characters"),
  description: z
    .string()
    .min(10, "Description must be at least 10 characters")
    .max(5000, "Description must be under 5,000 characters"),
});

const TYPES = {
  support: { label: "Support Ticket", color: "accent", icon: HelpCircleIcon },
  feature: { label: "Feature Request", color: "success", icon: Comment01Icon },
} as const;

interface SupportTicketCardProps {
  ticketData: SupportTicketDraft;
}

export function SupportTicketCard({
  ticketData,
}: Readonly<SupportTicketCardProps>) {
  const [isEditing, setIsEditing] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  // Only the user's edits are stored, so new ticket data never leaves a stale copy on screen.
  const [edits, setEdits] = useState<Partial<SupportTicketDraft>>({});
  const [errors, setErrors] = useState<Record<string, string>>({});

  const ticket: SupportTicketDraft = { ...ticketData, ...edits };
  const type = TYPES[ticket.type];

  const isValid = () => {
    const found = fieldErrors(supportTicketSchema, ticket);
    setErrors(found);
    if (Object.keys(found).length === 0) return true;
    toast.error("Please fix the validation errors");
    return false;
  };

  const handleSubmit = async () => {
    if (!isValid()) return;
    setIsSubmitting(true);
    try {
      const { type: ticketType, title, description } = ticket;
      const result = await supportApi.submitRequest({
        type: ticketType,
        title,
        description,
      });
      if (result.success)
        toast.success(
          `Support ticket submitted successfully! Ticket ID: ${result.ticket_id}`,
        );
      else toast.error(result.message || "Failed to submit support ticket");
    } catch (error) {
      console.error("Failed to submit support ticket:", error);
      toast.error("Failed to submit support ticket. Please try again.");
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <>
      <Box className="w-full max-w-xl overflow-hidden rounded-3xl bg-zinc-800">
        <Box className="flex items-center justify-between px-6 py-1">
          <Box className="flex flex-row items-center gap-2 pt-3 pb-2">
            <type.icon width={18} height={18} />
            <Chip size="sm" color={type.color} variant="soft">
              {type.label}
            </Chip>
          </Box>
        </Box>

        <Box className="flex flex-col gap-1 px-6">
          <Box className="flex items-center justify-between">
            <Box className="flex-1 text-lg font-semibold text-zinc-100">
              {ticket.title}
            </Box>
            <Button
              aria-label="Edit"
              isIconOnly
              size="sm"
              variant="ghost"
              tone="faint"
              hoverTone="bright"
              onPress={() => {
                setErrors({});
                setIsEditing(true);
              }}
              className="h-8 w-8"
            >
              <PencilEdit01Icon width={16} height={16} />
            </Button>
          </Box>

          <Separator className="my-1.5 bg-zinc-700" />

          {(ticket.user_name || ticket.user_email) && (
            <>
              <Box className="flex w-full items-center gap-2 text-sm text-gray-400">
                <Text>From:</Text>
                <Text className="font-medium text-gray-200">
                  {ticket.user_name || ticket.user_email}
                  {ticket.user_name && ticket.user_email && " "}
                  {ticket.user_name && ticket.user_email && (
                    <Text className="font-normal text-gray-400">
                      ({ticket.user_email})
                    </Text>
                  )}
                </Text>
              </Box>
              <Separator className="my-1.5 bg-zinc-700" />
            </>
          )}

          <ScrollShadow
            className={toneVariants({
              tone: "bright",
              className:
                "relative z-[1] overflow-y-auto text-sm leading-relaxed whitespace-pre-line",
            })}
          >
            <Box className="pb-5">{ticket.description}</Box>
          </ScrollShadow>
        </Box>

        <Box className="flex justify-end px-6 pb-5">
          <Button
            shape="pill"
            onPress={handleSubmit}
            isPending={isSubmitting}
            className="font-medium"
          >
            {isSubmitting ? "Submitting..." : "Submit Ticket"}
          </Button>
        </Box>
      </Box>

      <FormSheet
        title="Edit Support Ticket"
        isOpen={isEditing}
        onClose={() => setIsEditing(false)}
        onSave={() => {
          if (isValid()) setIsEditing(false);
        }}
        saveLabel="Save Changes"
      >
        <Box className="flex gap-2">
          {(["support", "feature"] as const).map((option) => (
            <Button
              key={option}
              size="sm"
              shape="pill"
              variant={ticket.type === option ? "primary" : "default-soft"}
              onPress={() => setEdits((prev) => ({ ...prev, type: option }))}
            >
              {option === "support" ? "Support" : "Feature Request"}
            </Button>
          ))}
        </Box>
        <Field
          label="Title"
          value={ticket.title}
          onChange={(title) => setEdits((prev) => ({ ...prev, title }))}
          placeholder="Brief description of your issue or request"
          error={errors.title}
        />
        <Field
          label="Description"
          value={ticket.description}
          onChange={(description) =>
            setEdits((prev) => ({ ...prev, description }))
          }
          placeholder="Please provide detailed information about your issue or feature request"
          error={errors.description}
          isMultiline
        />
      </FormSheet>
    </>
  );
}
