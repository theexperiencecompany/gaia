/**
 * `gaia-sim` CLI — drives the harness against a running GAIA API.
 *
 *   gaia-sim send --emulate telegram --user "$DEV_USER" --out t.jsonl "hi"
 *   gaia-sim run scenarios/plain-reply.yaml --out run.jsonl
 *
 * `send` is one-shot: mint + link the dev user, inject the message as that
 * platform user, await the streamed reply, write + print the transcript.
 * `run` executes a multi-turn YAML scenario and checks its transcript
 * assertions, exiting non-zero if any fail. `serve` keeps one bot up for a
 * driver that sends each message itself (serve.ts).
 */

import { mkdir, readFile, writeFile } from "node:fs/promises";
import { basename, join } from "node:path";
import { parse as parseYaml } from "yaml";
import { isEmulatablePlatform } from "./emulation";
import {
  resolveApiUrl,
  runScenario,
  type ScenarioResult,
  type SendResult,
  sendOneShot,
} from "./runner";
import type { Scenario } from "./scenario.types";
import { serve } from "./serve";
import type { TranscriptRecorder } from "./transcript";

/** Writes a line to stdout (transcript/data output). */
function out(line: string): void {
  process.stdout.write(`${line}\n`);
}

/** Active stderr capture buffer while running a scenario in --out-dir mode. */
let activeLogBuffer: string[] | null = null;

/** Writes a line to stderr (human-facing status/errors) and any active scenario log buffer. */
function log(line: string): void {
  if (activeLogBuffer) activeLogBuffer.push(line);
  process.stderr.write(`${line}\n`);
}

interface ParsedArgs {
  flags: Record<string, string>;
  positionals: string[];
}

/** Flags that take no value: the argument after one is never consumed as its value. */
const BOOLEAN_FLAGS = new Set(["no-outbound"]);

/** Parses `--key value` / `--key=value` / boolean `--key` flags and positional arguments. */
function parseArgs(argv: string[]): ParsedArgs {
  const flags: Record<string, string> = {};
  const positionals: string[] = [];
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg.startsWith("--")) {
      const eq = arg.indexOf("=");
      if (eq !== -1) {
        flags[arg.slice(2, eq)] = arg.slice(eq + 1);
      } else if (BOOLEAN_FLAGS.has(arg.slice(2))) {
        flags[arg.slice(2)] = "true";
      } else {
        const next = argv[i + 1];
        if (next !== undefined && !next.startsWith("--")) {
          flags[arg.slice(2)] = next;
          i += 1;
        } else {
          flags[arg.slice(2)] = "true";
        }
      }
    } else {
      positionals.push(arg);
    }
  }
  return { flags, positionals };
}

/** Prints usage help. */
function printUsage(): void {
  log(
    [
      "Usage:",
      "  gaia-sim send --emulate <platform> --user <email> [--out <file>] [--api <url>] [--channel <id>] [--settle <ms>] [--no-outbound] <message>",
      "  gaia-sim run <scenario.yaml> [--emulate <platform>] [--out <file>] [--api <url>] [--settle <ms>]",
      "  gaia-sim serve --emulate <platform> --control-port <port> --out <file> [--api <url>]",
      "",
      "  serve: one bot for every user until SIGTERM; POST /messages",
      "         {platformUserId, text, channelId?} sends as that user, POST /settle",
      "         answers once every followed conversation is idle.",
      "  --emulate on run: play the scenario on this platform instead of its own.",
      "  --settle <ms>: keep the outbound consumer alive this long after each",
      "                 reply stream closes, so a background-executor answer",
      "                 published afterwards lands in the transcript. SIGTERM",
      "                 while settling ends the window early, transcript intact.",
      "  --no-outbound:   do not consume the platform's outbound queue. For a",
      "                 message into a conversation another sender is already",
      '                 consuming for (a "done" or "stop" mid-run): two',
      "                 consumers split the deliveries between them.",
      "",
      "  platforms: discord | slack | telegram | whatsapp",
    ].join("\n"),
  );
}

/**
 * Warns loudly about each reason a backend-originated (proactive) message would
 * be missing from the transcript: no broker to consume from, or no settle window
 * to consume it in.
 */
function warnIfOutboundInvisible(settleMs: number): void {
  if (!process.env.RABBITMQ_URL) {
    log(
      "WARNING: RABBITMQ_URL is not set — the outbound consumer is disabled, so " +
        "backend-originated (proactive) messages will NOT appear as outbound-delivery events.",
    );
    return;
  }
  if (settleMs <= 0) {
    log(
      "WARNING: --settle is 0 — the consumer is torn down the moment the reply " +
        "stream closes. A turn that hands off to the background executor publishes " +
        "its real answer SECONDS LATER, so it will be missing here and drained into " +
        "a later run's transcript instead. Pass --settle 20000 for handoff turns.",
    );
  }
}

/** Parses `--settle <ms>`; rejects anything that is not a non-negative number. */
function parseSettleMs(raw: string | undefined): number {
  if (raw === undefined) return 0;
  const value = Number(raw);
  if (!Number.isFinite(value) || value < 0) {
    throw new Error(
      `--settle must be a non-negative number of ms, got "${raw}"`,
    );
  }
  return value;
}

/** Prints a transcript (JSONL to stdout) and optionally writes it to a file. */
function emitTranscript(
  transcript: TranscriptRecorder,
  outPath: string | undefined,
): void {
  out(transcript.toJsonl());
  if (outPath) log(`Transcript written to ${outPath}`);
  for (const event of transcript.getEvents()) {
    if (event.type !== "awaiting-approval") continue;
    for (const { approvalId, headline } of event.approvals) {
      log(
        `Waiting on approval ${approvalId} in ${event.conversationId}: ${headline}`,
      );
    }
  }
}

async function runSend(args: ParsedArgs): Promise<number> {
  const emulate = args.flags.emulate;
  const email = args.flags.user;
  const message = args.positionals.join(" ").trim();

  if (!emulate || !isEmulatablePlatform(emulate)) {
    log(`Error: --emulate must be one of discord|slack|telegram|whatsapp`);
    return 1;
  }
  if (!email) {
    log("Error: --user <email> is required");
    return 1;
  }
  if (!message) {
    log("Error: a message argument is required");
    return 1;
  }

  const apiUrl = resolveApiUrl(args.flags.api);
  const settleMs = parseSettleMs(args.flags.settle);
  const consumesOutbound = args.flags["no-outbound"] !== "true";
  if (consumesOutbound) warnIfOutboundInvisible(settleMs);
  log(`Emulating ${emulate} as ${email} against ${apiUrl}`);

  const result: SendResult = await sendOneShot({
    apiUrl,
    emulate,
    email,
    message,
    channelId: args.flags.channel,
    settleMs,
    consumesOutbound,
    outPath: args.flags.out,
  });

  log(`Injected as platform user ${result.user.platformUserId}`);
  emitTranscript(result.transcript, args.flags.out);
  return 0;
}

/** Captures stderr output (including `log()`) into `captured` while `fn` runs. */
async function withCapturedStderr<T>(
  enabled: boolean,
  captured: string[],
  fn: () => Promise<T>,
): Promise<T> {
  if (!enabled) return fn();
  const origWrite = process.stderr.write.bind(process.stderr);
  activeLogBuffer = captured;
  process.stderr.write = ((chunk: string | Uint8Array, ...rest: unknown[]) => {
    const text =
      typeof chunk === "string" ? chunk : Buffer.from(chunk).toString("utf8");
    for (const line of text.split("\n")) {
      if (line.length > 0 && captured[captured.length - 1] !== line) {
        captured.push(line);
      }
    }
    return origWrite(
      chunk,
      ...(rest as [BufferEncoding?, ((err?: Error | null) => void)?]),
    );
  }) as typeof process.stderr.write;
  try {
    return await fn();
  } finally {
    process.stderr.write = origWrite;
    activeLogBuffer = null;
  }
}

async function emitScenarioLog(
  outDir: string | undefined,
  scenarioSlug: string,
  capturedLogs: string[],
  lines: string[],
): Promise<void> {
  if (outDir) {
    await writeFile(
      join(outDir, `${scenarioSlug}.log`),
      `${[...capturedLogs, ...lines].join("\n")}\n`,
      "utf8",
    );
    for (const line of lines) out(line);
  } else {
    for (const line of lines) log(line);
  }
}

async function runSingleScenario(params: {
  scenarioPath: string;
  emulate: Scenario["emulate"] | undefined;
  apiUrl: string;
  settleOverride: number | undefined;
  outDir: string | undefined;
  singleOutPath: string | undefined;
  emitJsonl: boolean;
}): Promise<boolean> {
  const {
    scenarioPath,
    emulate,
    apiUrl,
    settleOverride,
    outDir,
    singleOutPath,
    emitJsonl,
  } = params;
  const scenarioSlug = basename(scenarioPath, ".yaml");
  const outPath = outDir
    ? join(outDir, `${scenarioSlug}.jsonl`)
    : singleOutPath;
  const capturedLogs: string[] = [];
  const started = Date.now();
  try {
    const { scenario, result } = await withCapturedStderr(
      Boolean(outDir),
      capturedLogs,
      async () => {
        const parsed = parseYaml(
          await readFile(scenarioPath, "utf8"),
        ) as Scenario;
        const loaded: Scenario = {
          ...parsed,
          emulate: emulate ?? parsed.emulate,
        };
        warnIfOutboundInvisible(settleOverride ?? loaded.settleMs ?? 0);
        log(`Running scenario "${loaded.name}" (emulate ${loaded.emulate})`);
        const runResult: ScenarioResult = await runScenario(
          loaded,
          apiUrl,
          settleOverride,
          outPath,
        );
        return { scenario: loaded, result: runResult };
      },
    );
    const elapsedSec = Math.round((Date.now() - started) / 1000);
    if (emitJsonl) emitTranscript(result.transcript, outPath);
    const summaryLines = [
      ...(outDir ? [`${scenarioSlug}: ${elapsedSec}s`] : []),
      result.passed
        ? `PASS: ${result.name} (${scenario.turns.length} turn(s))`
        : `FAIL: ${result.name}`,
      ...result.failures.map((f) => `  - ${f}`),
    ];
    await emitScenarioLog(outDir, scenarioSlug, capturedLogs, summaryLines);
    return result.passed;
  } catch (err) {
    const elapsedSec = Math.round((Date.now() - started) / 1000);
    const msg = err instanceof Error ? err.message : String(err);
    const errorLines = [
      ...(outDir ? [`${scenarioSlug}: ${elapsedSec}s`] : []),
      `gaia-sim failed: ${msg}`,
    ];
    await emitScenarioLog(outDir, scenarioSlug, capturedLogs, errorLines);
    return false;
  }
}

async function runRun(args: ParsedArgs): Promise<number> {
  const scenarioPaths = args.positionals;
  if (scenarioPaths.length === 0) {
    log("Error: a scenario file path is required");
    return 1;
  }
  if (scenarioPaths.length > 1 && args.flags.out) {
    log(
      "Error: --out accepts a single scenario; use --out-dir for multiple scenarios",
    );
    return 1;
  }
  const emulate = args.flags.emulate;
  if (emulate !== undefined && !isEmulatablePlatform(emulate)) {
    log(`Error: --emulate must be one of discord|slack|telegram|whatsapp`);
    return 1;
  }

  const apiUrl = resolveApiUrl(args.flags.api);
  const settleOverride =
    args.flags.settle === undefined
      ? undefined
      : parseSettleMs(args.flags.settle);
  const outDir = args.flags["out-dir"];
  if (outDir) await mkdir(outDir, { recursive: true });

  const failed: string[] = [];
  for (const scenarioPath of scenarioPaths) {
    const passed = await runSingleScenario({
      scenarioPath,
      emulate,
      apiUrl,
      settleOverride,
      outDir,
      singleOutPath: args.flags.out,
      emitJsonl: scenarioPaths.length === 1 && !outDir,
    });
    if (!passed) failed.push(basename(scenarioPath, ".yaml"));
  }
  if (failed.length > 0) {
    if (outDir) log(`failed scenarios: ${failed.join(" ")}`);
    return 1;
  }
  return 0;
}

async function runServe(args: ParsedArgs): Promise<number> {
  const emulate = args.flags.emulate;
  const controlPort = Number(args.flags["control-port"]);
  const outPath = args.flags.out;
  if (!emulate || !isEmulatablePlatform(emulate)) {
    log(`Error: --emulate must be one of discord|slack|telegram|whatsapp`);
    return 1;
  }
  if (!Number.isInteger(controlPort) || controlPort <= 0) {
    log("Error: --control-port <port> is required");
    return 1;
  }
  if (!outPath) {
    log("Error: --out <file> is required: it is the only record serve keeps");
    return 1;
  }
  await serve({
    apiUrl: resolveApiUrl(args.flags.api),
    emulate,
    controlPort,
    outPath,
    log,
  });
  return 0;
}

async function main(): Promise<number> {
  const [, , command, ...rest] = process.argv;
  const args = parseArgs(rest);

  switch (command) {
    case "send":
      return runSend(args);
    case "run":
      return runRun(args);
    case "serve":
      return runServe(args);
    default:
      printUsage();
      return command ? 1 : 0;
  }
}

// exitCode (not process.exit) lets pending stdout writes — the JSONL
// transcript can be large — flush before the process ends.
try {
  process.exitCode = await main();
} catch (error: unknown) {
  log(
    `gaia-sim failed: ${error instanceof Error ? error.message : String(error)}`,
  );
  process.exitCode = 1;
}
