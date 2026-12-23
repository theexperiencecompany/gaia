import { z } from "zod";
import { ApiError } from "../api/apiError";
import type {
  BriefDeliveryWorkflow,
  BriefDeliveryWorkflowsConflict,
} from "../api/generated";

/** The API's code for briefs that workflows still deliver to. */
const BLOCKED_CODE = "brief_delivery_workflows_exist";

const BriefDeliveryWorkflowsSchema = z.array(
  z.object({
    id: z.string(),
    title: z.string(),
  }) satisfies z.ZodType<BriefDeliveryWorkflow>,
);

/** A refused "off": the API's own words and the workflows still delivering to the brief. */
export type BriefsOffBlock = Pick<
  BriefDeliveryWorkflowsConflict,
  "message" | "workflows"
>;

/** What blocked turning briefs off, when that is why the save failed, else null. */
export function readBriefsOffBlock(error: unknown): BriefsOffBlock | null {
  if (!(error instanceof ApiError) || error.code !== BLOCKED_CODE) {
    return null;
  }
  return {
    message: error.message,
    workflows: BriefDeliveryWorkflowsSchema.parse(error.envelope?.workflows),
  };
}
