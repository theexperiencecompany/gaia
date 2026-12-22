/**
 * The dollar cap on live model calls. One ledger per machine, not per worktree:
 * parallel agents share one OpenCode Go allowance, so they share one budget.
 */
import { appendFileSync, existsSync, mkdirSync, readFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join } from "node:path";
import type { createOpenAICompatible } from "@ai-sdk/openai-compatible";
import { z } from "zod";

type MetadataExtractor = NonNullable<
  Parameters<typeof createOpenAICompatible>[0]["metadataExtractor"]
>;

const DEFAULT_DAILY_BUDGET_USD = 0.25;

const ledgerEntry = z.object({ at: z.string(), usd: z.number() });

/** What OpenCode reports with every response: the request at list price. */
const pricedResponse = z.object({
  usage: z.object({ opencode: z.object({ list_cost: z.number() }) }),
});

function ledgerPath(): string {
  return (
    process.env.E2E_SPEND_LEDGER ||
    join(homedir(), ".cache", "gaia-e2e", "model-spend.jsonl")
  );
}

export function dailyBudgetUsd(): number {
  const raw = process.env.E2E_DAILY_BUDGET_USD;
  if (raw === undefined || raw === "") return DEFAULT_DAILY_BUDGET_USD;
  return z.coerce.number().positive().parse(raw);
}

export function spentTodayUsd(now = new Date()): number {
  const path = ledgerPath();
  if (!existsSync(path)) return 0;
  const today = now.toISOString().slice(0, 10);
  return readFileSync(path, "utf8")
    .split("\n")
    .filter(Boolean)
    .map((line) => ledgerEntry.parse(JSON.parse(line)))
    .filter((entry) => entry.at.startsWith(today))
    .reduce((total, entry) => total + entry.usd, 0);
}

/** `fetch` that refuses once today's budget is spent, before the request leaves. */
export const budgetedFetch: typeof fetch = async (input, init) => {
  const spent = spentTodayUsd();
  const budget = dailyBudgetUsd();
  if (spent >= budget) {
    throw new Error(
      `e2e model budget spent: $${spent.toFixed(4)} of $${budget.toFixed(2)} today (UTC), shared by every worktree on this machine. ` +
        "Raise it for one run with E2E_DAILY_BUDGET_USD.",
    );
  }
  return fetch(input, init);
};

/** Books one response's cost. An unpriced response throws: the cap cannot count it. */
function book(response: unknown) {
  const usd = pricedResponse.parse(response).usage.opencode.list_cost;
  const path = ledgerPath();
  mkdirSync(dirname(path), { recursive: true });
  appendFileSync(
    path,
    `${JSON.stringify({ at: new Date().toISOString(), usd })}\n`,
  );
  // The key e2e reads a call's cost from, so its report shows real dollars.
  return { gateway: { cost: usd } };
}

/** Books each response in the ledger and hands its cost to the e2e report. */
export const spendExtractor: MetadataExtractor = {
  extractMetadata: async ({ parsedBody }) => book(parsedBody),
  createStreamExtractor: () => {
    let priced: unknown;
    return {
      processChunk: (chunk) => {
        if (pricedResponse.safeParse(chunk).success) priced = chunk;
      },
      buildMetadata: () => book(priced),
    };
  },
};
