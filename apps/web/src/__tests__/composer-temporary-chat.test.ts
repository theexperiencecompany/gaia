// @vitest-environment jsdom
import { afterEach, expect, it } from "vitest";
import { temporaryChats } from "@/features/chat/live/temporaryChat";
import { useComposerStore } from "@/stores/composerStore";

const saved = () =>
  JSON.parse(localStorage.getItem("composer-storage") ?? "null")?.state
    .inputText;

afterEach(() => {
  temporaryChats.useTemporaryChatStore.setState({ next: null, chat: null });
  useComposerStore.getState().resetComposer();
});

it("keeps no word of a draft on the device while a temporary chat is written in", () => {
  useComposerStore.setState({ inputText: "about my health" });
  expect(saved()).toBe("about my health");

  temporaryChats.useTemporaryChatStore.setState({ next: "without_memory" });
  expect(saved()).toBe("");

  useComposerStore.getState().resetComposer();
  useComposerStore.setState({ inputText: "more of it" });
  expect(saved()).toBe("");

  temporaryChats.useTemporaryChatStore.setState({ next: null });
  expect(saved()).toBe("more of it");
});
