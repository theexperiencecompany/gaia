// The approval a server needs before it is saved or run. The page that asks for it is web content,
// so the question is asked in a native dialog the page can neither draw over nor answer.

import { loadConfig, type ServerConfig } from "@gaia/shared/bridge-core";
import { dialog, type MessageBoxOptions } from "electron";
import { getMainWindow } from "../windows/main";

const CANCEL = 0;
const APPROVE = 1;

/** The longest text a native dialog shows whole on a small screen; past it the end could go unseen. */
const MAX_DETAIL_LENGTH = 1_000;

/** Control, formatting and separator characters: they hide, reorder or split the text around them. */
const DECEPTIVE = /[\p{C}\p{Zl}\p{Zp}]|(?! )\p{Zs}/gu;

/** One quoted value, with any character that could disguise it spelled out. */
function quote(value: string): string {
  return JSON.stringify(value).replace(
    DECEPTIVE,
    (char) => String.raw`\u{${char.codePointAt(0)?.toString(16)}}`,
  );
}

function quoteAll(values: string[]): string {
  return values.map(quote).join(" ");
}

/** What the server is, in full, except the values of its secrets. */
function describe(config: ServerConfig): string[] {
  if (config.type === "stdio") {
    const names = Object.keys(config.env ?? {});
    return [
      `Command: ${quoteAll([config.command, ...config.args])}`,
      `Environment variables: ${names.length > 0 ? quoteAll(names) : "none"}`,
    ];
  }
  if (config.type === "url") {
    const names = Object.keys(config.headers ?? {});
    return [
      `Address: ${quote(config.url)}`,
      `Headers: ${names.length > 0 ? quoteAll(names) : "none"}`,
    ];
  }
  return [
    `Folders: ${quoteAll(config.allow)}`,
    `Access: ${config.allowWrite ? "read and change files" : "read files"}`,
  ];
}

const QUESTIONS: Record<ServerConfig["type"], string> = {
  stdio: "Let GAIA run this command on this computer?",
  url: "Let GAIA use this server on this computer?",
  filesystem: "Let GAIA open these folders on this computer?",
};

/** Ask the person at this computer to approve a server; throws unless they do. */
export async function confirmServer(config: ServerConfig): Promise<void> {
  const replaced = loadConfig().servers.find(({ key }) => key === config.key);
  const detail = [
    `Name: ${quote(config.name)}`,
    ...describe(config),
    ...(replaced
      ? [`This replaces the server saved as ${quote(replaced.name)}.`]
      : []),
    "Allow it only if you asked for it and trust where it comes from.",
  ].join("\n\n");
  if (detail.length > MAX_DETAIL_LENGTH) {
    throw new Error("This server's setup is too long to show for approval");
  }

  const options: MessageBoxOptions = {
    type: "warning",
    title: "GAIA",
    message: QUESTIONS[config.type],
    detail,
    buttons: ["Cancel", "Allow"],
    defaultId: CANCEL,
    cancelId: CANCEL,
    noLink: true,
  };
  const window = getMainWindow();
  const { response } = await (window
    ? dialog.showMessageBox(window, options)
    : dialog.showMessageBox(options));
  if (response !== APPROVE) {
    throw new Error("Nothing was added because you didn't allow it");
  }
}
