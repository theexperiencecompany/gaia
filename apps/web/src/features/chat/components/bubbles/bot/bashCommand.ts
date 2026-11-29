/** An HTTP request a command makes: its method and the host and path it targets, query string dropped. */
export interface HttpRequestDescription {
  method: string;
  /** The URL's host, or null when the URL does not parse to one (a `$VAR` or a template). */
  host: string | null;
  /** `host/path` for a parsed URL, else the URL as typed without its query; empty when the command names none. */
  target: string;
}

export interface BashCommandDescription {
  /** The program the command runs, as typed (`npx` for `npx vitest`); null when it runs none. */
  program: string | null;
  /** The program whose logo fits: the tool a launcher starts (`vitest` for `npx vitest`), else `program`. */
  iconProgram: string | null;
  runningTitle: string;
  ranTitle: string;
  /** Set when the program is an HTTP client (curl, wget, httpie, xh). */
  http: HttpRequestDescription | null;
}

const COMMAND_OPERATORS = ["&&", "||", ";", "|", "&", "\n"] as const;
const ENV_ASSIGNMENT = /^[A-Za-z_][A-Za-z0-9_]*=/;
const DURATION = /^\d+(\.\d+)?[smhd]?$/;
const REDIRECT = /^\d*[<>]/;

// Setup a command leads with; the program that does the work comes after them.
const SHELL_SETUP_PROGRAMS = new Set([
  "cd",
  "pushd",
  "export",
  "set",
  "unset",
  "source",
  "umask",
]);
const CHANGE_DIRECTORY_PROGRAM = "cd";

// Wrappers that run the program after them; each lists the flags that take a value.
const WRAPPER_VALUE_FLAGS: Record<string, readonly string[]> = {
  sudo: ["-u", "-g", "-h", "-p", "-C", "-D", "-R", "-T", "-U"],
  env: ["-u", "-C"],
  time: [],
  nohup: [],
  command: [],
  exec: [],
  nice: ["-n"],
  timeout: ["-s", "-k"],
};
const WRAPPERS_TAKING_A_DURATION = new Set(["timeout"]);

// Launchers and the word sequences after them that start another tool.
const LAUNCHER_SEQUENCES: Record<string, readonly (readonly string[])[]> = {
  npx: [[]],
  bunx: [[]],
  uvx: [[]],
  pnpm: [["dlx"], ["exec"]],
  npm: [["exec"]],
  yarn: [["dlx"], ["exec"]],
  bun: [["x"]],
  uv: [["run"], ["tool", "run"]],
};
const MODULE_RUNNERS = new Set(["python", "python3"]);
const MODULE_FLAG = "-m";

// A subcommand that is only a verb for the word after it (`npm run build`).
const COMPOUND_SUBCOMMANDS = new Set(["run", "exec", "dlx", "compose", "x"]);

// Flags of each HTTP client, split by what they do with the word after them.
interface HttpFlagSpec {
  method: readonly string[];
  body: readonly string[];
  value: readonly string[];
}
const CURL_FLAGS: HttpFlagSpec = {
  method: ["-X", "--request"],
  body: [
    "-d",
    "--data",
    "--data-raw",
    "--data-binary",
    "--data-urlencode",
    "--json",
    "-F",
    "--form",
  ],
  value: [
    "-H",
    "--header",
    "-o",
    "--output",
    "-u",
    "--user",
    "-A",
    "--user-agent",
    "-e",
    "--referer",
    "-b",
    "--cookie",
    "-c",
    "--cookie-jar",
    "-m",
    "--max-time",
    "--connect-timeout",
    "-w",
    "--write-out",
    "-x",
    "--proxy",
    "-T",
    "--upload-file",
    "-z",
    "--time-cond",
    "-r",
    "--range",
    "-E",
    "--cert",
    "--resolve",
    "--retry",
    "-K",
    "--config",
    "-D",
    "--dump-header",
    "--cacert",
  ],
};
const WGET_FLAGS: HttpFlagSpec = {
  method: ["--method"],
  body: ["--post-data", "--post-file", "--body-data", "--body-file"],
  value: [
    "-O",
    "--output-document",
    "-o",
    "--output-file",
    "-a",
    "--append-output",
    "-P",
    "--directory-prefix",
    "-t",
    "--tries",
    "-T",
    "--timeout",
    "-U",
    "--user-agent",
    "-e",
    "--execute",
    "-w",
    "--wait",
    "--header",
    "--referer",
    "--user",
    "--password",
    "--load-cookies",
    "--save-cookies",
    "-i",
    "--input-file",
  ],
};
// httpie and xh: the method is a positional word, and body data is `key=value` items after the URL.
const HTTPIE_FLAGS: HttpFlagSpec = {
  method: [],
  body: [],
  value: [
    "-a",
    "--auth",
    "-A",
    "--auth-type",
    "-o",
    "--output",
    "-p",
    "--print",
    "--timeout",
    "--proxy",
    "--verify",
    "--session",
    "--session-read-only",
    "--cert",
    "--cert-key",
    "--max-redirects",
    "--format-options",
    "--ciphers",
  ],
};
const HTTP_CLIENT_FLAGS: Record<string, HttpFlagSpec> = {
  curl: CURL_FLAGS,
  wget: WGET_FLAGS,
  http: HTTPIE_FLAGS,
  https: HTTPIE_FLAGS,
  xh: HTTPIE_FLAGS,
};
const HTTPIE_CLIENTS = new Set(["http", "https", "xh"]);
const HTTP_METHOD_WORD = /^[A-Z]+$/;
const SCHEMED_URL = /^https?:\/\//i;
const SCHEMELESS_HOST = /^[a-z0-9-]+(\.[a-z0-9-]+)+(:\d+)?(\/|$)/i;
const DEFAULT_HTTP_METHOD = "GET";
const BODY_METHOD = "POST";

const GENERIC_RUNNING_TITLE = "Running a command";
const GENERIC_RAN_TITLE = "Ran a command";
const CHANGING_DIRECTORY_TITLE = "Changing directory";
const CHANGED_DIRECTORY_TITLE = "Changed directory";

/** Split a shell line into commands, each a list of raw words; quotes and escapes stay inside their word. */
function splitCommands(line: string): string[][] {
  const commands: string[][] = [];
  let words: string[] = [];
  let word = "";
  let quote: string | null = null;

  const endWord = () => {
    if (word) words.push(word);
    word = "";
  };
  const endCommand = () => {
    endWord();
    if (words.length > 0) commands.push(words);
    words = [];
  };

  for (let i = 0; i < line.length; i++) {
    const char = line[i];
    if (quote) {
      word += char;
      if (char === "\\" && quote === '"' && i + 1 < line.length) {
        word += line[++i];
      } else if (char === quote) {
        quote = null;
      }
      continue;
    }
    if (char === "\\" && i + 1 < line.length) {
      word += char + line[++i];
      continue;
    }
    if (char === '"' || char === "'" || char === "`") {
      quote = char;
      word += char;
      continue;
    }
    const operator = COMMAND_OPERATORS.find((op) => line.startsWith(op, i));
    if (operator) {
      endCommand();
      i += operator.length - 1;
      continue;
    }
    if (/\s/.test(char)) {
      endWord();
      continue;
    }
    word += char;
  }
  endCommand();
  return commands;
}

function baseName(word: string): string {
  return word.split("/").pop() ?? word;
}

/** The words of a command with its env assignments and wrappers (`sudo`, `time`) removed. */
function unwrap(words: readonly string[]): string[] {
  let index = 0;
  while (index < words.length) {
    const word = words[index];
    if (ENV_ASSIGNMENT.test(word)) {
      index++;
      continue;
    }
    const valueFlags = WRAPPER_VALUE_FLAGS[baseName(word)];
    if (!valueFlags) break;
    const wrapper = baseName(word);
    index++;
    while (index < words.length && words[index].startsWith("-")) {
      index += valueFlags.includes(words[index]) ? 2 : 1;
    }
    if (
      WRAPPERS_TAKING_A_DURATION.has(wrapper) &&
      DURATION.test(words[index])
    ) {
      index++;
    }
  }
  return words.slice(index);
}

function positionals(args: readonly string[]): string[] {
  return args.filter((arg) => !arg.startsWith("-") && !REDIRECT.test(arg));
}

/** The tool a launcher starts (`vitest` for `npx vitest`, `pytest` for `uv run pytest`), or null. */
function launchedTool(program: string, args: readonly string[]): string | null {
  if (MODULE_RUNNERS.has(program)) {
    const flagAt = args.indexOf(MODULE_FLAG);
    return flagAt >= 0 && args[flagAt + 1] ? args[flagAt + 1] : null;
  }
  const words = positionals(args);
  for (const sequence of LAUNCHER_SEQUENCES[program] ?? []) {
    if (sequence.every((word, at) => words[at] === word)) {
      const tool = words[sequence.length];
      return tool ? baseName(tool) : null;
    }
  }
  return null;
}

function titleSubject(program: string, args: readonly string[]): string {
  const [first, second] = positionals(args);
  if (!first) return program;
  const compound = COMPOUND_SUBCOMMANDS.has(first) && second;
  return compound ? `${program} ${first} ${second}` : `${program} ${first}`;
}

function unquote(word: string): string {
  const quoted = /^(["'])(.*)\1$/.exec(word);
  return quoted ? quoted[2] : word;
}

/** The host and path of a URL word, query string dropped; null when it is not a URL. */
function urlTarget(
  word: string,
): Pick<HttpRequestDescription, "host" | "target"> {
  const withScheme = SCHEMED_URL.test(word)
    ? word
    : SCHEMELESS_HOST.test(word)
      ? `https://${word}`
      : null;
  const parsed = withScheme ? parseUrl(withScheme) : null;
  if (!parsed) return { host: null, target: word.split("?")[0] };
  const path = parsed.pathname === "/" ? "" : parsed.pathname;
  return { host: parsed.hostname, target: `${parsed.host}${path}` };
}

// A URL the parser rejects is an unresolved template, not a failure: the row shows it unparsed.
function parseUrl(value: string): URL | null {
  try {
    return new URL(value);
  } catch {
    return null;
  }
}

/** A flag token split into its name and the value written onto it (`--data=x`, `-dx`), if any. */
function splitFlag(arg: string): {
  name: string;
  attached: string | undefined;
} {
  if (arg.startsWith("--")) {
    const equals = arg.indexOf("=");
    return equals > 0
      ? { name: arg.slice(0, equals), attached: arg.slice(equals + 1) }
      : { name: arg, attached: undefined };
  }
  return {
    name: arg.slice(0, 2),
    attached: arg.length > 2 ? arg.slice(2) : undefined,
  };
}

function takesValue(spec: HttpFlagSpec, name: string): boolean {
  return [...spec.method, ...spec.body, ...spec.value].includes(name);
}

/** The flag-value pairs of one HTTP client invocation: its method flag, whether a body flag was given, and its plain words. */
function scanHttpArgs(
  spec: HttpFlagSpec,
  args: readonly string[],
): { flagMethod: string | null; bodyFlag: boolean; words: string[] } {
  let flagMethod: string | null = null;
  let bodyFlag = false;
  const words: string[] = [];
  for (let i = 0; i < args.length; i++) {
    const arg = args[i];
    if (REDIRECT.test(arg)) continue;
    if (!arg.startsWith("-")) {
      words.push(unquote(arg));
      continue;
    }
    const { name, attached } = splitFlag(arg);
    if (!takesValue(spec, name)) continue;
    const value = attached ?? args[++i];
    if (value === undefined) break;
    if (spec.method.includes(name)) flagMethod = unquote(value).toUpperCase();
    if (spec.body.includes(name)) bodyFlag = true;
  }
  return { flagMethod, bodyFlag, words };
}

/** An HTTP client's request: its method (flag, httpie positional, or the body's default) and its URL's host and path. */
function describeHttpRequest(
  program: string,
  spec: HttpFlagSpec,
  args: readonly string[],
): HttpRequestDescription {
  const { flagMethod, bodyFlag, words } = scanHttpArgs(spec, args);
  const httpie = HTTPIE_CLIENTS.has(program);
  let positionalMethod: string | null = null;
  if (httpie && words.length > 1 && HTTP_METHOD_WORD.test(words[0])) {
    positionalMethod = words.shift() ?? null;
  }
  const url = httpie
    ? words[0]
    : (words.find(
        (word) => SCHEMED_URL.test(word) || SCHEMELESS_HOST.test(word),
      ) ?? words[0]);
  const itemsGiven = httpie && words.slice(1).some((word) => /[=:]/.test(word));
  const bodyGiven = httpie ? itemsGiven : bodyFlag;
  const method =
    flagMethod ??
    positionalMethod ??
    (bodyGiven ? BODY_METHOD : DEFAULT_HTTP_METHOD);
  return {
    method,
    ...(url === undefined ? { host: null, target: "" } : urlTarget(url)),
  };
}

/** What a shell command runs: its program, the logo's program, and the row's titles. */
export function describeBashCommand(command: string): BashCommandDescription {
  const commands = splitCommands(command)
    .map(unwrap)
    .filter((words) => words.length > 0);
  const doingWork = commands.find(
    (words) => !SHELL_SETUP_PROGRAMS.has(baseName(words[0])),
  );
  const [lead, ...args] = doingWork ?? commands[0] ?? [];
  if (!lead) {
    return {
      program: null,
      iconProgram: null,
      runningTitle: GENERIC_RUNNING_TITLE,
      ranTitle: GENERIC_RAN_TITLE,
      http: null,
    };
  }
  const program = baseName(lead);
  if (program === CHANGE_DIRECTORY_PROGRAM) {
    return {
      program,
      iconProgram: program,
      runningTitle: CHANGING_DIRECTORY_TITLE,
      ranTitle: CHANGED_DIRECTORY_TITLE,
      http: null,
    };
  }
  const httpSpec = HTTP_CLIENT_FLAGS[program];
  const http = httpSpec ? describeHttpRequest(program, httpSpec, args) : null;
  // A client run without a URL (`curl --version`) is titled as the program, not as a request.
  if (http?.target) {
    const title = http.target;
    return {
      program,
      iconProgram: program,
      runningTitle: title,
      ranTitle: title,
      http,
    };
  }
  const subject = titleSubject(program, args);
  return {
    program,
    iconProgram: launchedTool(program, args) ?? program,
    runningTitle: `Running ${subject}`,
    ranTitle: `Ran ${subject}`,
    http: null,
  };
}
