/**
 * Unified `/temporary` command: a chat GAIA learns nothing from and deletes when it ends.
 *
 * `/temporary memory` lets GAIA read the user's memories in it; `/new` ends it.
 *
 * @module
 */

import type { BotCommand, CommandExecuteParams } from "../types";
import { handleTemporaryChat } from "../utils/commands";
import { parseTextArgs } from "../utils/text";

const WITH_MEMORY = "memory";

/** `/temporary` command definition. */
export const temporaryCommand: BotCommand = {
  name: "temporary",
  description: "Start a chat GAIA doesn't keep or learn from",
  options: [
    {
      name: WITH_MEMORY,
      description: "Let GAIA use your memories in it",
      type: "boolean",
    },
  ],

  async execute({
    gaia,
    target,
    ctx,
    args,
    rawText,
  }: CommandExecuteParams): Promise<void> {
    const usesMemory =
      args.memory === true ||
      (rawText !== undefined &&
        parseTextArgs(rawText).subcommand === WITH_MEMORY);
    await target.sendEphemeral(
      await handleTemporaryChat(gaia, ctx, usesMemory),
    );
  },
};
