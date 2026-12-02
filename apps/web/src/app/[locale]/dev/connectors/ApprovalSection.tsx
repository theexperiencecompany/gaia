"use client";

import {
  REST_WRITE_APPROVAL,
  RUN_CONNECTOR_CALL,
  SDK_SCRIPT_APPROVAL,
} from "@/app/[locale]/dev/connectors/fixtures";
import ApprovalRequestSection from "@/features/chat/components/bubbles/bot/ApprovalRequestSection";
import {
  type ApprovalReceipt,
  ToolCallRow,
} from "@/features/chat/components/bubbles/bot/ToolCallRow";
import { APPROVAL_COPY } from "@/features/chat/constants/approvalCopy";
import { GalleryCell, GallerySection } from "./GalleryCell";

const SETTLED_ROWS: { state: string; outcome?: ApprovalReceipt }[] = [
  { state: "waiting for approval" },
  {
    state: "approved, running",
    outcome: {
      status: "approved",
      decider: "user",
      action: "executing",
      feedback: null,
    },
  },
  {
    state: "approved, executed",
    outcome: {
      status: "approved",
      decider: "user",
      action: "executed",
      feedback: "Sent to team@acme.dev",
    },
  },
  {
    state: "denied with a reason",
    outcome: {
      status: "denied",
      decider: "user",
      action: null,
      feedback: "Not until Monday",
    },
  },
];

export function ApprovalSection() {
  return (
    <GallerySection
      id="approval"
      title="Connector write approval"
      note="A settled approval is not a card: it is a chip on its tool's row, so approved and denied render as ToolCallRow."
    >
      <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
        <GalleryCell component="ApprovalRequestSection" state="REST write: ask">
          <ApprovalRequestSection data={REST_WRITE_APPROVAL} />
        </GalleryCell>
        <GalleryCell
          component="ApprovalRequestSection"
          state="REST write: options menu open"
          script={{ pressLabel: APPROVAL_COPY.moreOptions }}
        >
          <div className="min-h-56">
            <ApprovalRequestSection data={REST_WRITE_APPROVAL} />
          </div>
        </GalleryCell>
        <GalleryCell
          component="ApprovalRequestSection"
          state="SDK script: ask, no always allow"
        >
          <ApprovalRequestSection data={SDK_SCRIPT_APPROVAL} />
        </GalleryCell>
      </div>
      <div className="grid grid-cols-1 gap-6 md:grid-cols-2">
        {SETTLED_ROWS.map(({ state, outcome }) => (
          <GalleryCell key={state} component="ToolCallRow" state={state}>
            <ToolCallRow
              call={RUN_CONNECTOR_CALL}
              isLast
              awaitingApproval={!outcome}
              approvalOutcome={outcome}
            />
          </GalleryCell>
        ))}
      </div>
    </GallerySection>
  );
}
