import type { ComposePhase } from "../../lib/compose-progress.types.js";
import type { VolumeFile } from "../../lib/volume-backups.js";

export interface RestoreOptions {
  postgresFile?: string;
  /** The backup's apps/api/.env; its INSTANCE_SECRET decrypts the dump's credentials. */
  apiEnvFile?: string;
  fromDir?: string;
  dryRun?: boolean;
}

export interface ResolvedRestoreFiles {
  postgresFile?: string;
  apiEnvFile?: string;
  volumeFiles: VolumeFile[];
  /** The run's MongoDB dump: the backup predates PostgreSQL and cannot be restored. */
  legacyMongoDump?: string;
}

/** What a restore tells its caller as it goes. */
export interface RestoreReporter {
  /** The id of each restoreParts entry as the restore starts on it. */
  onPart: (id: string) => void;
  /** The restart: compose's phases, once every part is back. */
  onRestart: (phase: ComposePhase) => void;
}

/** What a restore left behind: the install, and either GAIA restarted or the upgrades its data waits for. */
export interface RestoreOutcome {
  repoPath: string;
  startedServices: number;
  /** The labels of the upgrade steps the restored data needs; GAIA's server is left stopped until 'gaia up' runs them. */
  pendingUpgrades: string[];
}
