import { Box, Button, Sheet, Text, TextEntry } from "@card-kit";
import { approvalsApi, toast } from "@card-kit/app";
import { ShieldIcon } from "@icons";
import { useState } from "react";
import {
  type ApprovalDecision,
  type ApprovalRequestData,
  approvalAgeSeconds,
  formatApprovalAge,
} from "../chat/approvals";
import { isSettledOutcome } from "../chat/batchOutcome";
import { flattenArgsPreview } from "../utils/argsPreview";
import { surfaceVariants } from "./surface";

interface SheetDecision {
  decision: ApprovalDecision;
  feedback: string;
}

interface ApprovalReviewSheetProps {
  items: ApprovalRequestData[];
  open: boolean;
  onClose: () => void;
}

/**
 * Bottom sheet for 3+ pending approvals. Same rows as the inline cards, one
 * Submit flushing only what's decided — the rest stay pending, and rows that
 * arrive mid-review never reset existing decisions (keyed by approval_id).
 */
export function ApprovalReviewSheet({
  items,
  open,
  onClose,
}: Readonly<ApprovalReviewSheetProps>) {
  const [decisions, setDecisions] = useState<Record<string, SheetDecision>>({});
  const [submitting, setSubmitting] = useState(false);
  const [openedAt] = useState(() => Date.now());

  const toggle = (approvalId: string, decision: ApprovalDecision) => {
    setDecisions((prev) => {
      const next = { ...prev };
      if (next[approvalId]?.decision === decision) {
        delete next[approvalId];
      } else {
        next[approvalId] = {
          decision,
          feedback: next[approvalId]?.feedback ?? "",
        };
      }
      return next;
    });
  };

  const setFeedback = (approvalId: string, feedback: string) => {
    setDecisions((prev) =>
      prev[approvalId]
        ? { ...prev, [approvalId]: { ...prev[approvalId], feedback } }
        : prev,
    );
  };

  const decidedIds = Object.keys(decisions);

  const submit = async () => {
    if (decidedIds.length === 0 || submitting) return;
    setSubmitting(true);
    try {
      const response = await approvalsApi.postApprovalBatchDecision({
        decisions: decidedIds.map((approval_id) => ({
          approval_id,
          decision: decisions[approval_id].decision,
          feedback: decisions[approval_id].feedback.trim() || undefined,
        })),
      });
      const removeDecision = (approvalId: string) => {
        setDecisions((prev) => {
          const next = { ...prev };
          delete next[approvalId];
          return next;
        });
      };
      for (const outcome of response.outcomes) {
        if (isSettledOutcome(outcome)) removeDecision(outcome.approval_id);
      }
      const kept = response.outcomes.filter((o) => !isSettledOutcome(o));
      if (kept.length > 0) {
        toast.error("Some approvals couldn't be submitted — please try again");
      }
    } catch {
      toast.error("Couldn't submit your decisions — please try again");
    } finally {
      setSubmitting(false);
    }
  };

  const groups = new Map<string, ApprovalRequestData[]>();
  for (const item of items) {
    const key = item.integration_name ?? "Other";
    const list = groups.get(key) ?? [];
    list.push(item);
    groups.set(key, list);
  }
  const totals = [...groups.entries()]
    .map(([name, list]) => `${list.length} ${name}`)
    .join(", ");

  return (
    <Sheet
      title={
        <>
          <ShieldIcon width={18} className="shrink-0 text-warning" />
          <Text>
            {items.length} actions need your approval ({totals})
          </Text>
        </>
      }
      isOpen={open}
      onClose={onClose}
      footer={
        <>
          <Text className="text-xs text-ink-faint">
            Each decision acts immediately; Submit closes up and tells your
            agent.
          </Text>
          <Button
            isDisabled={decidedIds.length === 0 || submitting}
            onPress={submit}
            variant="primary"
          >
            {`Submit (${decidedIds.length})`}
          </Button>
        </>
      }
    >
      {[...groups.entries()].map(([name, list]) => (
        <Box key={name}>
          <Box className="mb-1 text-2xs font-medium uppercase tracking-wide text-ink-faint">
            {name}
          </Box>
          <Box className="mb-3 space-y-2">
            {list.map((item) => {
              const picked = decisions[item.approval_id]?.decision ?? null;
              const preview = flattenArgsPreview(item.args_preview ?? {});
              const shown = preview.rows.slice(0, 6);
              const hidden =
                preview.rows.length - shown.length + preview.omitted;
              return (
                <Box
                  key={item.approval_id}
                  data-testid="sheet-row"
                  className={surfaceVariants({ tone: "inset", size: "sm" })}
                >
                  <Box className="text-sm leading-snug text-ink">
                    {item.description.headline}
                  </Box>
                  {item.asked_at && (
                    <Box className="mt-0.5 text-2xs text-ink-faint">
                      {formatApprovalAge(
                        approvalAgeSeconds(item.asked_at, openedAt),
                      )}
                    </Box>
                  )}
                  {shown.length > 0 && (
                    <Box className="mt-1.5 space-y-0.5">
                      {shown.map((row) => (
                        <Box
                          key={`${row.group ?? "top"}:${row.key}`}
                          className="text-xs text-ink-muted"
                        >
                          <Text className="text-ink-faint">
                            {row.group != null ? `${row.group} ` : ""}
                            {row.key.replaceAll("_", " ")}:{" "}
                          </Text>
                          {row.value}
                        </Box>
                      ))}
                      {hidden > 0 && (
                        <Box className="text-2xs text-ink-faint">
                          +{hidden} more
                        </Box>
                      )}
                    </Box>
                  )}
                  <Box className="mt-2 flex items-center gap-2">
                    <Button
                      size="sm"
                      variant={
                        picked === "approve" ? "primary" : "default-soft"
                      }
                      onPress={() => toggle(item.approval_id, "approve")}
                    >
                      Approve
                    </Button>
                    <Button
                      size="sm"
                      variant={picked === "deny" ? "danger" : "default-soft"}
                      onPress={() => toggle(item.approval_id, "deny")}
                    >
                      Deny
                    </Button>
                    {picked === "deny" && (
                      <TextEntry
                        className="flex-1"
                        placeholder="Why? (optional)"
                        value={decisions[item.approval_id]?.feedback ?? ""}
                        onChange={(feedback) =>
                          setFeedback(item.approval_id, feedback)
                        }
                      />
                    )}
                  </Box>
                </Box>
              );
            })}
          </Box>
        </Box>
      ))}
    </Sheet>
  );
}
