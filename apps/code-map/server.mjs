/**
 * Answers "how does this work?" about the release it was built from, with CodeGraph.
 *
 * It reads the source in the folder it is started in.
 *
 * POST /explore {"query": "..."} returns the code that answers it and the calls between it, as text.
 * One question runs at a time: each takes about a second and 400 MB, and this holds no more than that.
 */
import { execFile } from "node:child_process";
import { createServer } from "node:http";
import { promisify } from "node:util";

const PORT = Number(process.env.PORT ?? 8940);
const MAX_QUERY_CHARS = 500;
const MAX_BODY_BYTES = 4096;
const MAX_WAITING = 20;
const MAX_FILES = "6";
const TIMEOUT_MS = 20_000;
const MAX_OUTPUT_BYTES = 4 * 1024 * 1024;

const run = promisify(execFile);
const release = process.env.RELEASE ?? "unreleased";
let last = Promise.resolve();
let waiting = 0;

class Refused extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

/** Run one exploration after those before it. The query is an argument after --, never a flag or a shell word. */
async function explore(query) {
  if (waiting >= MAX_WAITING) throw new Refused(503, "busy, ask again shortly");
  waiting += 1;
  const mine = last.then(() =>
    run("codegraph", ["explore", "--max-files", MAX_FILES, "--", query], {
      timeout: TIMEOUT_MS,
      maxBuffer: MAX_OUTPUT_BYTES,
    }),
  );
  last = mine.then(
    () => undefined,
    () => undefined,
  );
  try {
    return (await mine).stdout;
  } finally {
    waiting -= 1;
  }
}

async function readQuery(request) {
  let body = "";
  for await (const chunk of request) {
    body += chunk;
    if (body.length > MAX_BODY_BYTES) throw new Refused(413, "the question is too long");
  }
  let query;
  try {
    ({ query } = JSON.parse(body));
  } catch {
    throw new Refused(400, "the body is not JSON");
  }
  if (typeof query !== "string" || !query.trim())
    throw new Refused(400, "query must say what to look for");
  return query.trim().slice(0, MAX_QUERY_CHARS);
}

function answer(response, status, body) {
  response.writeHead(status, { "content-type": "application/json" });
  response.end(JSON.stringify(body));
}

const server = createServer(async (request, response) => {
  try {
    if (request.method === "GET" && request.url === "/health")
      return answer(response, 200, { release });
    if (request.method !== "POST" || request.url !== "/explore")
      throw new Refused(404, "POST /explore");
    const text = await explore(await readQuery(request));
    return answer(response, 200, { release, text });
  } catch (error) {
    const status = error instanceof Refused ? error.status : 500;
    if (status === 500) console.error("explore failed", error);
    return answer(response, status, {
      error: status === 500 ? "the code could not be read" : error.message,
    });
  }
});

server.listen(PORT, () => console.log(`code map of ${release} on ${PORT}`));
process.on("SIGTERM", () => server.close());
