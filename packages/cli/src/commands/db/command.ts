// `gaia db` — one-off work on a self-host install's database.

import { Command } from "commander";
import { CLI_COMMAND_DESCRIPTIONS } from "../../../../../libs/shared/ts/src/cli/command-manifest.js";
import { runDbMigrateCommand } from "./handler.js";

export const dbCommand = new Command("db").description(
  CLI_COMMAND_DESCRIPTIONS.db,
);

dbCommand
  .command("migrate")
  .description(
    "Move the data an install kept in MongoDB, before GAIA moved to PostgreSQL, into PostgreSQL",
  )
  .action(async () => {
    await runDbMigrateCommand();
  });
