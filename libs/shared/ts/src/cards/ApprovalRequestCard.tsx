import {
  ActionMenu,
  Box,
  Button,
  Paragraph,
  Text,
  TextEntry,
  toolkitIcon,
} from "@card-kit";
import { approvalsApi, toast } from "@card-kit/app";
import { useMemo, useState } from "react";
import { APPROVAL_COPY } from "../chat/approvalCopy";
import type {
  ApprovalDecision,
  ApprovalRequestData,
  ApprovalScope,
} from "../chat/approvals";
import {
  approvalAgeSeconds,
  formatApprovalAge,
  needsReconfirm,
} from "../chat/approvals";
import { endAfterDecision } from "../utils/approvalSettle";
import { flattenArgsPreview } from "../utils/argsPreview";
import { ShieldAlertIcon } from "./brand-icons";
import { surfaceVariants } from "./surface";

/** Labelled facts in the card's inner panel. */
function detailRows(
  rows: readonly ApprovalRequestData["description"]["details"][number][],
) {
  return (
    <Box
      className={surfaceVariants({
        tone: "inset",
        size: "sm",
        className: "mt-3 space-y-2",
      })}
    >
      {rows.map((detail) => (
        <Box key={detail.label} className="text-xs">
          <Box className="mb-0.5 text-2xs text-ink-faint">{detail.label}</Box>
          <Box
            className={
              detail.code
                ? "whitespace-pre-wrap break-all font-mono text-ink"
                : "break-words text-ink"
            }
          >
            {detail.value}
          </Box>
        </Box>
      ))}
    </Box>
  );
}

interface ApprovalRequestCardProps {
  data: ApprovalRequestData;
  /** A batch decision ("Approve all"/"Decline all") is in flight — lock this card
   * so a per-card click can't send a second, conflicting decision for the same id. */
  disabled?: boolean;
}

/** Every argument of the call, for anyone who wants more than the plain-language facts. */
function ArgsPreview({ args }: Readonly<{ args: Record<string, unknown> }>) {
  const { rows, omitted } = useMemo(() => flattenArgsPreview(args), [args]);
  if (rows.length === 0) return null;
  let lastGroup: string | null = null;
  return (
    <Box
      className={surfaceVariants({
        tone: "inset",
        size: "sm",
        className: "mt-2 space-y-2",
      })}
    >
      {rows.map((row) => {
        const showGroup = row.group !== null && row.group !== lastGroup;
        lastGroup = row.group;
        return (
          <Box key={`${row.group ?? "top"}:${row.key}:${row.value}`}>
            {showGroup && (
              <Box className="mb-1 text-2xs font-medium uppercase tracking-wide text-ink-muted">
                {row.group}
              </Box>
            )}
            <Box className="text-xs">
              <Box className="mb-0.5 text-2xs text-ink-faint">
                {row.key.replace(/^./, (char) => char.toUpperCase())}
              </Box>
              <Box className="text-ink">{row.value}</Box>
            </Box>
          </Box>
        );
      })}
      {omitted > 0 && (
        <Box className="text-2xs text-ink-faint">+{omitted} more</Box>
      )}
    </Box>
  );
}

type Phase = "idle" | "reconfirm" | "submitting";

export function ApprovalRequestCard({
  data,
  disabled = false,
}: Readonly<ApprovalRequestCardProps>) {
  const [submitting, setSubmitting] = useState<ApprovalDecision | null>(null);
  const [feedback, setFeedback] = useState("");
  const [phase, setPhase] = useState<Phase>("idle");
  const [showAllArgs, setShowAllArgs] = useState(false);
  const [openedAt] = useState(() => Date.now());
  const locked = submitting !== null || disabled || phase === "submitting";

  const ageSeconds = approvalAgeSeconds(data.asked_at, openedAt);
  const isOld = needsReconfirm(ageSeconds);
  const { description } = data;
  const facts = description.details.filter((detail) => !detail.expandable);
  const longText = description.details.filter((detail) => detail.expandable);
  // Facts that already say the whole call leave nothing behind "Show all".
  const hasMoreToShow = longText.length > 0 || !description.covers_call;
  const integrationIcon = data.integration_name
    ? toolkitIcon(data.integration_name, 20)
    : null;

  const submit = async (
    decision: ApprovalDecision,
    scope: ApprovalScope = "once",
  ) => {
    setSubmitting(decision);
    setPhase("submitting");
    // A note rides either decision, as on the review sheet: with Approve it is the
    // change, and the work asks again with it instead of running the call as it stands.
    try {
      const outcome = await approvalsApi.postApprovalDecision(
        data.approval_id,
        {
          decision,
          feedback: feedback.trim() || undefined,
          scope,
        },
      );
      // The server's screen ends the card with the action's result; reaching the
      // catch means the submit genuinely failed.
      if (endAfterDecision(decision, outcome) === null) {
        setSubmitting(null);
        setPhase("idle");
        toast.error(APPROVAL_COPY.alreadyDecided);
        return;
      }
    } catch {
      toast.error(APPROVAL_COPY.submitFailed);
      setSubmitting(null);
      setPhase("idle");
    }
  };

  const onApproveTap = () => {
    if (isOld && phase === "idle") {
      setPhase("reconfirm");
      return;
    }
    // No commit grace: the tap IS the decision. The ledger CAS makes a
    // double tap harmless, so there is nothing a waiting room would protect.
    void submit("approve");
  };

  if (data.status !== "waiting") return null;

  if (phase === "reconfirm") {
    return (
      <Box
        className={surfaceVariants({
          className: "w-full max-w-md text-ink-strong",
        })}
      >
        <Box className="text-sm leading-snug text-ink">
          {`Asked ${formatApprovalAge(ageSeconds).replace("asked ", "")} ago — still want this?`}
        </Box>
        <Box className="mt-1 text-xs text-ink-muted">
          {description.headline}
        </Box>
        <Box className="mt-3 flex items-center gap-2">
          <Button
            size="sm"
            onPress={() => {
              setPhase("idle");
              onApproveTap();
            }}
            variant="primary"
          >
            {APPROVAL_COPY.reconfirmApprove}
          </Button>
          <Button
            variant="default-soft"
            size="sm"
            onPress={() => setPhase("idle")}
          >
            {APPROVAL_COPY.back}
          </Button>
        </Box>
      </Box>
    );
  }

  return (
    <Box
      className={surfaceVariants({
        className: "w-full max-w-md text-ink-strong",
      })}
    >
      <Box className="flex items-start gap-2.5">
        <Box className="flex size-8 shrink-0 items-center justify-center rounded-xl bg-inset">
          {integrationIcon ?? (
            <ShieldAlertIcon width={17} height={17} className="text-warning" />
          )}
        </Box>
        <Box className="min-w-0 flex-1">
          <Paragraph className="text-xs font-medium text-warning">
            {APPROVAL_COPY.needsApproval}
            {data.integration_name && (
              <Text className="font-normal text-ink-faint">
                {APPROVAL_COPY.inIntegration(data.integration_name)}
              </Text>
            )}
          </Paragraph>
          <Box className="text-sm leading-snug text-ink">
            {description.headline}
          </Box>
          {ageSeconds != null && (
            <Box className="mt-0.5 text-2xs text-ink-faint">
              {formatApprovalAge(ageSeconds)}
            </Box>
          )}
        </Box>
      </Box>

      {data.auto_reason?.trim() && (
        <Box className="mt-2 text-xs leading-snug text-ink-muted">
          {data.auto_reason.trim()}
        </Box>
      )}

      {facts.length > 0 && detailRows(facts)}

      {description.details.length === 0 || showAllArgs ? (
        <>
          {longText.length > 0 && detailRows(longText)}
          {!description.covers_call && <ArgsPreview args={data.args_preview} />}
        </>
      ) : (
        hasMoreToShow && (
          <Button
            className="mt-1 self-start"
            size="sm"
            variant="ghost"
            inset="none"
            tone="muted"
            onPress={() => setShowAllArgs(true)}
          >
            {APPROVAL_COPY.showAllDetails}
          </Button>
        )
      )}

      <Box className="mt-3 flex flex-wrap items-center gap-2">
        <TextEntry
          className="w-full sm:w-auto sm:flex-1"
          value={feedback}
          onChange={setFeedback}
          isDisabled={locked}
          placeholder={APPROVAL_COPY.feedbackPlaceholder}
        />
        <Button
          size="sm"
          isDisabled={locked}
          onPress={onApproveTap}
          variant="primary"
        >
          {APPROVAL_COPY.approve}
        </Button>
        <Button
          variant="default-soft"
          size="sm"
          isDisabled={locked}
          onPress={() => submit("deny")}
        >
          {APPROVAL_COPY.deny}
        </Button>
        {!data.always_asks && (
          <ActionMenu
            aria-label={APPROVAL_COPY.moreOptions}
            isDisabled={locked}
            actions={[
              {
                id: "always",
                label: APPROVAL_COPY.alwaysAllow(description.action),
                hint: APPROVAL_COPY.alwaysAllowHint,
                onPress: () => submit("approve", "always_tool"),
              },
            ]}
          />
        )}
      </Box>
    </Box>
  );
}
