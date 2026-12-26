"use client";

import { useState } from "react";

const KEY = "tasks:flow-notes";

const readAll = (): Record<string, string> =>
  JSON.parse(localStorage.getItem(KEY) ?? "{}");

/** The test page's own server, beside the API. */
const NOTES_URL = new URL("/try/note", process.env.NEXT_PUBLIC_API_BASE_URL);

/** A note on one moment: kept in this browser, and sent to the notes file when it changes. */
export function useStoredText(id: string) {
  const [saved, setSaved] = useState(() => readAll()[id] ?? "");
  const [text, setText] = useState(saved);
  const [state, setState] = useState<string>();

  const save = async () => {
    const said = text.trim();
    if (said === saved) return;
    localStorage.setItem(KEY, JSON.stringify({ ...readAll(), [id]: said }));
    setSaved(said);
    const { ok } = await fetch(NOTES_URL, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ about: id, text: said || "(note removed)" }),
    });
    setState(ok ? "Saved" : "Only saved in this browser");
  };

  return { text, setText, save, state };
}
