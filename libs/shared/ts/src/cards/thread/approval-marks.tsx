import { Box, Chip, TruncatedText } from "@card-kit";
import type { ApprovalLabels } from "../../chat/approvals";
import { approvalLabel } from "../../chat/approvals";
import { ShieldAlertIcon } from "../brand-icons";
import type { ApprovalReceipt } from "./thread.types";

// Shown in place of the running spinner so the tree explains why a step is stuck on HIL approval.
export function WaitingForApprovalPill() {
  return (
    <Box className="flex shrink-0 items-center gap-1 text-2xs font-medium text-warning">
      <ShieldAlertIcon width={13} height={13} />
      Waiting for approval
    </Box>
  );
}

interface ApprovalChip {
  label: string;
  color: "success" | "danger" | "warning";
}

const APPROVAL_CHIP: ApprovalLabels<ApprovalChip | null> = {
  pending: null,
  autoApproved: { label: "Auto-approved", color: "success" },
  status: {
    approved: { label: "Approved", color: "success" },
    approved_with_change: { label: "Approved with a change", color: "success" },
    denied: { label: "Denied", color: "danger" },
    expired: { label: "Expired", color: "warning" },
    cancelled: { label: "Cancelled", color: "warning" },
    withdrawn: { label: "Withdrawn", color: "warning" },
  },
  action: {
    executing: { label: "Approved", color: "success" },
    executed: { label: "Executed", color: "success" },
    failed: { label: "Failed", color: "danger" },
    unknown: { label: "Unknown", color: "warning" },
  },
};

export function ApprovalOutcomeChip({
  outcome,
}: Readonly<{ outcome: ApprovalReceipt }>) {
  const chip = approvalLabel(outcome, APPROVAL_CHIP);
  if (!chip) return null;
  return (
    // flex-1 from a zero basis: the feedback takes only the room the tool's label leaves.
    <Box className="ml-2 inline-flex min-w-0 flex-1 items-center gap-1.5">
      <Chip
        size="sm"
        variant="soft"
        color={chip.color}
        className="h-5 shrink-0 text-3xs"
      >
        <Chip.Label>{chip.label}</Chip.Label>
      </Chip>
      {outcome.feedback && (
        <TruncatedText className="text-3xs text-ink-faint">
          {outcome.feedback}
        </TruncatedText>
      )}
    </Box>
  );
}
