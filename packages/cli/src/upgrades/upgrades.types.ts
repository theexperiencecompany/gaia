/** The self-host install a data upgrade step reads and changes. */
export interface UpgradeInstall {
  repoPath: string;
  /** The folder compose runs from (packages/cli/selfhost). */
  dockerDir: string;
  /** The install's compose `-f` files and env file, the arguments after `compose`. */
  composeArgs: readonly string[];
  /** The install builds its images from source (gaia up --build, gaia update --git). */
  build: boolean;
  /** The GAIA release it runs (GAIA_VERSION), recorded with each step it applies. */
  version: string;
}

/** One data upgrade: registered once in registry.ts, applied at most once per install. */
export interface UpgradeStep {
  /** Stable forever: the applied record is keyed by it. */
  id: string;
  /** What it does, as its progress line. */
  label: string;
  /**
   * It readies the database's tables itself, as an older release had them, so it
   * runs before this release changes them.
   */
  runsBeforeSchema?: true;
  /** A cheap probe: whether this install's data still needs the step; never asked once applied. */
  needed: (install: UpgradeInstall) => Promise<boolean>;
  /** Do the work; a rerun after a partial run must be safe. */
  run: (install: UpgradeInstall) => Promise<void>;
  /** Throw unless the data is right; the step is recorded only after this passes. */
  verify: (install: UpgradeInstall) => Promise<void>;
}

/** What the runner tells its caller as it goes. */
export interface UpgradeReporter {
  /** Called once, after probing: the lines the upgrade will show, none when nothing is pending. */
  onPlan: (parts: readonly { id: string; label: string }[]) => void;
  onPart: (id: string) => void;
}
