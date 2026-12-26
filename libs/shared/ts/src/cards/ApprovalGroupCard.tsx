import { Box, Button } from "@card-kit";
import { approvalsApi, isAskedAtMessageBox, toast } from "@card-kit/app";
import { ShieldIcon } from "@icons";
import { useState } from "react";
import type { ApprovalDecision, ApprovalRequestData } from "../chat";
import { isSettledOutcome } from "../chat/batchOutcome";
import { ApprovalRequestCard } from "./ApprovalRequestCard";
import { ApprovalReviewSheet } from "./ApprovalReviewSheet";
import { surfaceVariants } from "./surface";

interface ApprovalGroupCardProps {
  items: ApprovalRequestData[];
}

/**
 * Pending approvals render as cards; a decided one is a chip on its tool's row
 * (ApprovalOutcomeChip). Several pending get a review bar for the whole set.
 * A decision writes back to this message's
 * tool_data via TextBubble's resolver, so it survives reload.
 */
export function ApprovalGroupCard({ items }: Readonly<ApprovalGroupCardProps>) {
  const [batchSubmitting, setBatchSubmitting] =
    useState<ApprovalDecision | null>(null);

  const pending = items.filter((item) => item.status === "waiting");
  const [sheetOpen, setSheetOpen] = useState(false);

  const decideAll = async (decision: ApprovalDecision) => {
    setBatchSubmitting(decision);
    try {
      const response = await approvalsApi.postApprovalBatchDecision({
        decisions: pending.map((item) => ({
          approval_id: item.approval_id,
          decision,
        })),
      });
      // A decided card ends when the server's screen updates its item.
      if (response.outcomes.some((o) => !isSettledOutcome(o))) {
        toast.error("Some approvals couldn't be submitted, please try again");
      }
    } catch {
      toast.error("Couldn't submit your decisions, please try again");
    } finally {
      setBatchSubmitting(null);
    }
  };

  return (
    <Box className="flex w-full max-w-2xl flex-col gap-3">
      {pending.length > 1 && !isAskedAtMessageBox && (
        <Box
          className={surfaceVariants({
            className: "flex w-full items-center gap-3",
          })}
        >
          <ShieldIcon width={18} className="shrink-0 text-warning" />
          <Box className="min-w-0 flex-1 text-sm text-ink">
            {pending.length} actions need your approval
          </Box>
          <Button
            size="sm"
            isDisabled={batchSubmitting !== null}
            onPress={() => decideAll("approve")}
            variant="primary"
          >
            Approve all
          </Button>
          <Button
            variant="default-soft"
            size="sm"
            isDisabled={batchSubmitting !== null}
            onPress={() => decideAll("deny")}
          >
            Decline all
          </Button>
          {pending.length >= 3 && (
            <Button
              variant="default-soft"
              size="sm"
              isDisabled={batchSubmitting !== null}
              onPress={() => setSheetOpen(true)}
            >
              {`Review ${pending.length}`}
            </Button>
          )}
        </Box>
      )}
      {pending.length > 0 && (
        <Box
          className={
            pending.length === 1 ? "" : "grid grid-cols-1 gap-3 sm:grid-cols-2"
          }
        >
          {pending.map((item) => (
            <ApprovalRequestCard
              key={item.approval_id}
              data={item}
              disabled={batchSubmitting !== null}
            />
          ))}
        </Box>
      )}
      <ApprovalReviewSheet
        items={pending}
        open={sheetOpen}
        onClose={() => setSheetOpen(false)}
      />
    </Box>
  );
}
