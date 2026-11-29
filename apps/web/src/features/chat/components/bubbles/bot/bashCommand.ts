export interface BashCommandDescription {
  /** The program the command runs, as typed (`npx` for `npx vitest`); null when it runs none. */
  program: string | null;
  /** The program whose logo fits: the tool a launcher starts (`vitest` for `npx vitest`), else `program`. */
  iconProgram: string | null;
  runningTitle: string;
  ranTitle: string;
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
    };
  }
  const program = baseName(lead);
  if (program === CHANGE_DIRECTORY_PROGRAM) {
    return {
      program,
      iconProgram: program,
      runningTitle: CHANGING_DIRECTORY_TITLE,
      ranTitle: CHANGED_DIRECTORY_TITLE,
    };
  }
  const subject = titleSubject(program, args);
  return {
    program,
    iconProgram: launchedTool(program, args) ?? program,
    runningTitle: `Running ${subject}`,
    ranTitle: `Ran ${subject}`,
  };
}
