import { ApiError } from "@shared/api";
import type {
  BriefDeliveryTask,
  BriefDeliveryTasksConflict,
} from "@shared/api/generated";
import { z } from "zod";

import { API_ERROR_CODES } from "@/lib/api/errorCodes";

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
  if (
    !(error instanceof ApiError) ||
    error.code !== API_ERROR_CODES.BRIEF_DELIVERY_TASKS_EXIST
  ) {
    return null;
  }
  return {
    message: error.message,
    tasks: BriefDeliveryTasksSchema.parse(error.envelope?.tasks),
  };
}
