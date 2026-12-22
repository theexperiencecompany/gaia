/**
 * claude-view-symlink — every `.claude/*` directory that mirrors a `.agents/*`
 * one stays a symlink, so each agent surface reads one copy of the same rules.
 * A tracked second copy drifts: `.claude/skills` did, skill by skill, before
 * this gate existed, and a materialized `.claude/rules` splits the repo-wide
 * rules the same way.
 */
import { lstatSync, realpathSync } from "node:fs";

const VIEWS = [
  { view: ".claude/skills", source: ".agents/skills" },
  { view: ".claude/rules", source: ".agents/rules" },
];

function fix({ view, source }) {
  const relative = `../${source}`;
  return `rm -rf ${view} && ln -s ${relative} ${view} (move anything only in ${view} into ${source} first)`;
}

/** Every pair whose view is not a symlink resolving to its source, with the reason. */
function failures() {
  const broken = [];
  for (const pair of VIEWS) {
    const { view, source } = pair;
    let stats;
    try {
      stats = lstatSync(view);
    } catch {
      broken.push({ ...pair, reason: `${view} does not exist.` });
      continue;
    }
    if (!stats.isSymbolicLink()) {
      const kind = stats.isDirectory() ? "directory" : "file";
      broken.push({ ...pair, reason: `${view} is a real ${kind}, not a symlink.` });
      continue;
    }
    let target;
    try {
      target = realpathSync(view);
    } catch {
      broken.push({ ...pair, reason: `${view} is a dangling symlink.` });
      continue;
    }
    let expected;
    try {
      expected = realpathSync(source);
    } catch {
      broken.push({ ...pair, reason: `${source} does not exist.` });
      continue;
    }
    if (target !== expected) {
      broken.push({ ...pair, reason: `${view} resolves to ${target}, not ${source}.` });
    }
  }
  return broken;
}

/** Fails unless every Claude view directory is a symlink to its `.agents` twin. */
export function runClaudeViewSymlink() {
  const broken = failures();
  if (broken.length > 0) {
    for (const pair of broken) {
      console.error(`❌ claude-view-symlink gate FAILED — ${pair.reason}`);
      console.error(`Fix: ${fix(pair)}`);
    }
    process.exit(1);
  }
  for (const { view, source } of VIEWS) {
    console.log(`✅ claude-view-symlink: ${view} -> ${source}`);
  }
}
