/** What a person receives when the Worker dies with their email half handled. */
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { afterEach, beforeEach, expect, it } from "vitest";
import gaiaRequest from "./gaia-request.json" with { type: "json" };
import { bundleWorker, Harness } from "./harness";

const KEY = "welcome-email:user-1";
const WAIT_MS = 2_000;

let state: string;
let before: Harness;
let after: Harness;

beforeEach(async () => {
  state = mkdtempSync(path.join(tmpdir(), "email-worker-"));
  before = new Harness(await bundleWorker(WAIT_MS), state);
});
afterEach(async () => {
  await after.dispose();
  rmSync(state, { recursive: true, force: true });
});

/** The engine's storage outlives the process; the local engine resumes when the API asks again. */
async function dieAndComeBack(): Promise<string> {
  await expect.poll(() => before.attempts.length).toBe(1);
  await before.dispose();
  after = new Harness(await bundleWorker(WAIT_MS), state);
  return (await after.deliver(gaiaRequest, KEY)).id;
}

it("never mails twice when it dies after Cloudflare took the email", async () => {
  before.answerDelayMs = 3_000;
  await before.deliver(gaiaRequest, KEY);
  const id = await dieAndComeBack();

  expect((await after.ended(id)).status).toBe("errored");
  expect(after.attempts).toEqual([]);
  expect(after.alerts).toHaveLength(1);
  expect(after.alerts[0]).toContain("may have gone out");
});

it("sends the email it was waiting to retry when it died", async () => {
  before.refusals = ["E_DAILY_LIMIT_EXCEEDED"];
  await before.deliver(gaiaRequest, KEY);
  await expect.poll(() => before.refused).toBe(1);
  await new Promise((settled) => setTimeout(settled, WAIT_MS / 4));
  const id = await dieAndComeBack();

  expect((await after.ended(id)).status).toBe("complete");
  expect(after.attempts).toHaveLength(1);
  expect(after.alerts).toEqual([]);
});
