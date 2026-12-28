// Clone lines among the lines this branch ADDS (SonarCloud's gate, not jscpd's ~0.8%
// repo-wide). Reached through `checks.mjs duplication`; never run directly.
import { execFile, execFileSync, execSync } from "node:child_process";
import {
  mkdtempSync,
  readFileSync,
  realpathSync,
  writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";

const DUPLICATION_THRESHOLD = 3;

// The jscpd this script's own checkout installed, so the gate runs the same way
// from any working directory.
const JSCPD_BIN = join(
  dirname(fileURLToPath(import.meta.url)),
  "../../../node_modules/.bin/jscpd",
);

/** The formats a clone of a changed line can be in: jscpd never matches Python to TypeScript. */
export function formatsReached(changed, formats) {
  const python = changed.some((file) => file.endsWith(".py"));
  const typescript = changed.some((file) => /\.[jt]sx?$/.test(file));
  // jscpd reads an empty list as every format it knows.
  if (!python && !typescript) return formats;
  return formats.filter((format) => (format === "python" ? python : typescript));
}

export async function cmdDuplication() {
  // GAIA_PR_BASE first: a stacked PR's payload names the trunk, not its parent,
  // and a merge_group's base is a commit, not a branch — `changes.sh base-rev`
  // owns turning either into a revision.
  const baseRef = process.env.GAIA_PR_BASE || process.env.GITHUB_BASE_REF;
  const BASE = baseRef
    ? execFileSync("bash", ["scripts/ci/changes.sh", "base-rev"], {
        encoding: "utf8",
      }).trim()
    : "origin/master";

  const sh = (cmd) =>
    execSync(cmd, { encoding: "utf8", maxBuffer: 64 * 1024 * 1024 });

  // jscpd reports resolved paths (macOS /private/var, not /var), so compare against the resolved root.
  const repoRoot = realpathSync(sh("git rev-parse --show-toplevel").trim());
  const rel = (p) =>
    p.startsWith(`${repoRoot}/`) ? p.slice(repoRoot.length + 1) : p;

  let base;
  try {
    base = sh(`git merge-base ${BASE} HEAD`).trim();
  } catch {
    // Shallow clone or no common ancestor: fall back to the base ref tip.
    try {
      base = sh(`git rev-parse --verify ${BASE}^{commit}`).trim();
    } catch {
      console.error(
        `checks duplication: could not resolve base "${BASE}". ` +
          "Fetch it first (git fetch origin <branch>).",
      );
      process.exit(2);
    }
  }

  // Lines added on the new side, per file (working tree vs base, so uncommitted
  // changes count too — this is meant to run before you push).
  const added = new Map();
  let currentFile = null;
  for (const line of sh(`git diff --unified=0 ${base}`).split("\n")) {
    if (line.startsWith("+++ ")) {
      const p = line.slice(4).trim();
      currentFile = p === "/dev/null" ? null : p.replace(/^b\//, "");
    } else if (line.startsWith("@@") && currentFile) {
      const m = /\+(\d+)(?:,(\d+))?/.exec(line);
      if (m) {
        const start = Number(m[1]);
        const count = m[2] === undefined ? 1 : Number(m[2]);
        let set = added.get(currentFile);
        if (!set) added.set(currentFile, (set = new Set()));
        for (let i = 0; i < count; i++) set.add(start + i);
      }
    }
  }

  // jscpd honours .gitignore alone, so a scratch copy excluded through
  // .git/info/exclude would be scanned and could become the reference source of
  // a real clone. Ignore every path git would not ship before detection.
  const gitIgnored = execFileSync(
    "git",
    ["ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory"],
    { cwd: repoRoot, encoding: "utf8", maxBuffer: 64 * 1024 * 1024 },
  )
    .split("\0")
    .filter(Boolean)
    .map((p) => `${repoRoot}/${p}${p.endsWith("/") ? "**" : ""}`);
  const outDir = mkdtempSync(join(tmpdir(), "jscpd-"));
  const config = JSON.parse(
    readFileSync(join(repoRoot, "config/.jscpd.json"), "utf8"),
  );
  const configPath = join(outDir, "jscpd.json");
  writeFileSync(
    configPath,
    JSON.stringify({
      ...config,
      format: formatsReached([...added.keys()], config.format),
      ignore: [...config.ignore, ...gitIgnored],
    }),
  );
  const { stderr } = await promisify(execFile)(
    JSCPD_BIN,
    [
      "-c",
      configPath,
      "--reporters",
      "json",
      // The report counts the files it analyzed; only the summary names them.
      "--summary",
      "--summary-top",
      String(Number.MAX_SAFE_INTEGER),
      "--output",
      outDir,
      "--silent",
      ".",
    ],
    { cwd: repoRoot, maxBuffer: 64 * 1024 * 1024 },
  );
  process.stderr.write(stderr);
  const report = JSON.parse(
    readFileSync(join(outDir, "jscpd-report.json"), "utf8"),
  );

  // Files jscpd analyzed — defines the denominator scope, like SonarCloud.
  const analyzed = new Set(report.summary.files.map((f) => rel(f.path)));
  if (analyzed.size !== report.statistics.total.sources) {
    throw new Error(
      `jscpd analyzed ${report.statistics.total.sources} files but named ${analyzed.size}`,
    );
  }

  // Lines covered by at least one clone, per file.
  const covered = new Map();
  const cover = (f, s, e) => {
    let set = covered.get(f);
    if (!set) covered.set(f, (set = new Set()));
    for (let i = s; i <= e; i++) set.add(i);
  };
  for (const d of report.duplicates) {
    cover(rel(d.firstFile.name), d.firstFile.start, d.firstFile.end);
    cover(rel(d.secondFile.name), d.secondFile.start, d.secondFile.end);
  }

  // Changed lines that fall inside a duplicated block, in analyzed files only.
  let changedLines = 0;
  let dupChangedLines = 0;
  const offenders = [];
  for (const [file, addedSet] of added) {
    if (!analyzed.has(file)) continue;
    changedLines += addedSet.size;
    const cov = covered.get(file);
    if (!cov) continue;
    let n = 0;
    for (const ln of addedSet) if (cov.has(ln)) n++;
    if (n > 0) {
      dupChangedLines += n;
      offenders.push([file, n]);
    }
  }

  const density =
    changedLines === 0 ? 0 : (dupChangedLines / changedLines) * 100;
  console.log(
    `Duplication on changed lines (estimate vs ${BASE}): ${density.toFixed(2)}%  ` +
      `(${dupChangedLines}/${changedLines} changed lines in duplicated blocks)`,
  );
  if (offenders.length) {
    console.log("Files contributing duplicated changed lines:");
    for (const [f, n] of offenders.sort((a, b) => b[1] - a[1])) {
      console.log(`  ${String(n).padStart(4)}  ${f}`);
    }
  }
  console.log(`Limit: <= ${DUPLICATION_THRESHOLD}% (SonarCloud is authoritative).`);

  if (density > DUPLICATION_THRESHOLD) {
    console.error(
      `\n❌ duplicates gate FAILED — ${density.toFixed(2)}% of your changed lines` +
        ` sit inside copy-pasted blocks (limit ${DUPLICATION_THRESHOLD}%).`,
    );
    console.error(
      "\nWhy: copy-pasted logic drifts — one copy gets fixed, the other rots into a" +
        " bug — and forces every reader to learn which variant to trust.",
    );
    console.error(
      "\nFix: for each file under 'Files contributing duplicated changed lines'" +
        " above, extract the duplicated block into a single shared function and call" +
        " it from both sites — put cross-app helpers in libs/shared/ts/src (imported" +
        " as @gaia/shared), feature-local ones in that feature's utils. Do not paste" +
        " the block a third time.",
    );
    console.error(
      '\nRule: .claude/rules/general.md § "DRY — Search Before You Build" and root' +
        " CLAUDE.md (never write the same code twice). SonarCloud stays authoritative.",
    );
    process.exit(1);
  }
}
