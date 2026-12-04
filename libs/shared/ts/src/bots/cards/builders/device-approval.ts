import type { DeviceApprovalCard } from "../../../api/generated";
import type { Card } from "../types";

export type DeviceApprovalRequiredData = DeviceApprovalCard;

const APPROVE_LABEL = "Approve";

/** The link to the approve page; the approval itself happens there, signed in. */
export function buildDeviceApprovalCards(
  data: DeviceApprovalRequiredData,
): Card[] {
  return [
    {
      title: `Approve device ${data.code}`,
      accent: "warning",
      status: { label: "New device", tone: "warning" },
      blocks: [{ kind: "text", markdown: data.message }],
      actions: [{ kind: "link", label: APPROVE_LABEL, url: data.approve_url }],
    },
  ];
}
