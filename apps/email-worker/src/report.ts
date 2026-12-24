import type { UndeliveredEmailReport } from "@gaia/shared/api/generated";
import type { Env } from "./env";

const REPORT_PATH = "/api/v1/webhook/email/undelivered";

/** Tell GAIA an email will not be sent; its delivery alerts group these and post them to Slack. */
export async function reportUndelivered(
  env: Pick<Env, "API_ORIGIN" | "EMAIL_WORKER_TOKEN">,
  report: UndeliveredEmailReport,
): Promise<void> {
  const response = await fetch(`${env.API_ORIGIN}${REPORT_PATH}`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${env.EMAIL_WORKER_TOKEN}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify(report),
  });
  if (!response.ok) throw new Error(`GAIA answered ${response.status}`);
}
