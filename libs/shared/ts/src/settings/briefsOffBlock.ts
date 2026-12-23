import { z } from "zod";
import { ApiError } from "../api/apiError";
import type {
  BriefDeliveryTask,
  BriefDeliveryTasksConflict,
} from "../api/generated";

/** The API's code for briefs that tasks still deliver to. */
const BLOCKED_CODE = "brief_delivery_tasks_exist";

const BriefDeliveryTasksSchema = z.array(
  z.object({
    id: z.string(),
    title: z.string(),
  }) satisfies z.ZodType<BriefDeliveryTask>,
);

/** A refused "off": the API's own words and the tasks still delivering to the brief. */
export type BriefsOffBlock = Pick<
  BriefDeliveryTasksConflict,
  "message" | "tasks"
>;

/** What blocked turning briefs off, when that is why the save failed, else null. */
export function readBriefsOffBlock(error: unknown): BriefsOffBlock | null {
  if (!(error instanceof ApiError) || error.code !== BLOCKED_CODE) {
    return null;
  }
  return {
    message: error.message,
    tasks: BriefDeliveryTasksSchema.parse(error.envelope?.tasks),
  };
}
