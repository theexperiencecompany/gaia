import { create } from "zustand";
import {
  createJSONStorage,
  devtools,
  persist,
  type StateStorage,
} from "zustand/middleware";
import { useShallow } from "zustand/react/shallow";
import type { UploadedFilePreview } from "@/features/chat/components/files/FilePreview";
import {
  DEFAULT_DEV_COMMS_MODEL,
  DEFAULT_DEV_EXECUTOR_MODEL,
} from "@/features/chat/constants/devModels";
import { stripLocalePrefix } from "@/i18n/config";
import { unsavedChat } from "@/lib/unsavedChat";
import type {
  ReplyToMessageData,
  SelectedCalendarEventData,
  SelectedWorkflowData,
  WorkflowSelectionOptions,
} from "@/stores/composerStore.types";
import type { AttachedFileData } from "@/types/shared/fileTypes";
import type { ComposerMode } from "@/types/shared/searchTypes";

interface ComposerState {
  // Text input state
  pendingPrompt: string | null;
  /**
   * Send `pendingPrompt` as the user's turn on arrival instead of dropping it
   * into the composer. Onboarding's web path uses this so the first message
   * shows up as a real user bubble with GAIA's streamed reply under it.
   */
  inputText: string;

  // Mode and tool selection
  selectedMode: Set<ComposerMode>;
  selectedTool: string | null;
  selectedToolCategory: string | null;

  // File management
  uploadedFiles: UploadedFilePreview[];
  uploadedFileData: AttachedFileData[];

  // Selections attached to the next message
  selectedWorkflow: SelectedWorkflowData | null;
  workflowAutoSend: boolean;
  selectedCalendarEvent: SelectedCalendarEventData | null;

  // Reply-to-message selection (never persisted: a reload must not restore a
  // reply target the user has forgotten about)
  replyToMessage: ReplyToMessageData | null;

  // DEV-ONLY model selection (chat-header selector; only used in development)
  useDefaultModels: boolean;
  commsModel: string;
  executorModel: string;
}

interface ComposerActions {
  // Text input actions
  appendToInput: (text: string) => void;
  setPendingPrompt: (prompt: string | null) => void;
  clearPendingPrompt: () => void;
  setInputText: (text: string) => void;
  appendToInputText: (text: string) => void;
  clearInputText: () => void;

  // Mode and tool actions
  setSelectedMode: (mode: Set<ComposerMode>) => void;
  setSelectedTool: (tool: string | null, category?: string | null) => void;
  setSelectedToolCategory: (category: string | null) => void;
  clearToolSelection: () => void;

  // File management actions
  setUploadedFiles: (files: UploadedFilePreview[]) => void;
  addUploadedFile: (file: UploadedFilePreview) => void;
  replaceUploadedFile: (tempId: string, file: UploadedFilePreview) => void;
  removeUploadedFile: (fileId: string) => void;
  setUploadedFileData: (data: AttachedFileData[]) => void;
  addUploadedFileData: (data: AttachedFileData) => void;
  removeUploadedFileData: (fileId: string) => void;
  clearAllFiles: () => void;

  // Selection actions
  selectWorkflow: (
    workflow: SelectedWorkflowData,
    options?: WorkflowSelectionOptions,
  ) => void;
  clearSelectedWorkflow: () => void;
  selectCalendarEvent: (event: SelectedCalendarEventData) => void;
  clearSelectedCalendarEvent: () => void;

  // Reply-to-message actions
  setReplyToMessage: (message: ReplyToMessageData | null) => void;
  clearReplyToMessage: () => void;

  // DEV-ONLY model selection actions
  setUseDefaultModels: (use: boolean) => void;
  setCommsModel: (model: string) => void;
  setExecutorModel: (model: string) => void;

  // Reset actions
  resetComposer: () => void;
}

type ComposerStore = ComposerState & ComposerActions;

const initialState: ComposerState = {
  // Text input state
  pendingPrompt: null,
  inputText: "",

  // Mode and tool selection
  selectedMode: new Set([null]),
  selectedTool: null,
  selectedToolCategory: null,

  // File management
  uploadedFiles: [],
  uploadedFileData: [],

  // Selections attached to the next message
  selectedWorkflow: null,
  workflowAutoSend: false,
  selectedCalendarEvent: null,

  // Reply-to-message selection
  replyToMessage: null,

  // DEV-ONLY model selection
  useDefaultModels: true,
  commsModel: DEFAULT_DEV_COMMS_MODEL,
  executorModel: DEFAULT_DEV_EXECUTOR_MODEL,
};

/**
 * 1: the two selection stores were folded into this one.
 * 2: selections are no longer persisted (see `partializeComposer`).
 */
const COMPOSER_STORAGE_VERSION = 2;

/** Keys of the standalone selection stores this slice replaced. */
const LEGACY_SELECTION_KEYS = [
  "workflow-selection-storage",
  "calendar-event-selection-storage",
] as const;

const forgetLegacySelections = (): void => {
  for (const key of LEGACY_SELECTION_KEYS) {
    globalThis.localStorage?.removeItem(key);
  }
};

/**
 * Only the draft survives a reload. A workflow or calendar selection that
 * outlives the session can auto-send something the user never meant to.
 */
const partializeComposer = (state: ComposerStore) => ({
  // What is written in a temporary chat is never kept on the device.
  inputText: unsavedChat.isOpen() ? "" : state.inputText,
  pendingPrompt: state.pendingPrompt,
  useDefaultModels: state.useDefaultModels,
  commsModel: state.commsModel,
  executorModel: state.executorModel,
});

type PersistedComposerState = ReturnType<typeof partializeComposer>;

/** Version 1 also persisted the selections; they must not be restored. */
type PersistedComposerStateV1 = PersistedComposerState &
  Pick<
    ComposerState,
    "selectedWorkflow" | "workflowAutoSend" | "selectedCalendarEvent"
  >;

export const migrateComposerState = (
  persisted: unknown,
  version: number,
): PersistedComposerState => {
  if (version >= COMPOSER_STORAGE_VERSION) {
    return persisted as PersistedComposerState;
  }
  const {
    selectedWorkflow: _workflow,
    workflowAutoSend: _autoSend,
    selectedCalendarEvent: _event,
    ...draft
  } = persisted as PersistedComposerStateV1;
  return draft;
};

const COMPOSER_PERSIST_DEBOUNCE_MS = 400;

/**
 * Debounced localStorage wrapper so typing in the composer doesn't synchronously
 * serialize and flush localStorage on every keystroke. Pending writes flush on
 * pagehide/visibilitychange so drafts still survive reloads and tab switches.
 */
function createDebouncedLocalStorage(): StateStorage {
  const pending = new Map<string, string>();
  let timer: ReturnType<typeof setTimeout> | null = null;
  let listenersBound = false;

  const flush = () => {
    if (timer !== null) {
      clearTimeout(timer);
      timer = null;
    }
    if (typeof window === "undefined" || pending.size === 0) return;
    for (const [k, v] of pending) {
      try {
        window.localStorage.setItem(k, v);
      } catch {
        // Storage quota / private browsing errors are non-fatal for drafts.
      }
    }
    pending.clear();
  };

  const bindFlushListeners = () => {
    if (listenersBound || typeof window === "undefined") return;
    listenersBound = true;
    const onHide = () => {
      if (document.visibilityState === "hidden") flush();
    };
    document.addEventListener("visibilitychange", onHide);
    window.addEventListener("pagehide", flush);
  };

  return {
    getItem: (name) => {
      if (pending.has(name)) return pending.get(name) ?? null;
      if (typeof window === "undefined") return null;
      return window.localStorage.getItem(name);
    },
    setItem: (name, value) => {
      if (typeof window === "undefined") return;
      // Flush synchronously in test runs so persistence assertions read the written value immediately.
      if (typeof process !== "undefined" && process.env.VITEST) {
        window.localStorage.setItem(name, value);
        return;
      }
      pending.set(name, value);
      bindFlushListeners();
      if (timer !== null) clearTimeout(timer);
      timer = setTimeout(flush, COMPOSER_PERSIST_DEBOUNCE_MS);
    },
    removeItem: (name) => {
      pending.delete(name);
      if (typeof window === "undefined") return;
      window.localStorage.removeItem(name);
    },
  };
}

export const useComposerStore = create<ComposerStore>()(
  devtools(
    persist(
      (set) => ({
        ...initialState,

        // Text input actions
        appendToInput: (text) => {
          set({ pendingPrompt: text }, false, "appendToInput");
          // Navigate to chat page if not already there
          if (
            typeof window !== "undefined" &&
            stripLocalePrefix(window.location.pathname).startsWith("/c") ===
              false
          ) {
            // Use Next.js programmatic navigation
            window.location.assign("/c");
          }
        },

        setPendingPrompt: (pendingPrompt) =>
          set({ pendingPrompt }, false, "setPendingPrompt"),

        clearPendingPrompt: () => {
          set({ pendingPrompt: null }, false, "clearPendingPrompt");
        },

        setInputText: (inputText) => {
          set({ inputText }, false, "setInputText");
        },

        appendToInputText: (text) =>
          set(
            (state) => {
              const newText = state.inputText
                ? `${state.inputText} ${text}`
                : text;
              return { inputText: newText };
            },
            false,
            "appendToInputText",
          ),

        clearInputText: () => {
          set({ inputText: "" }, false, "clearInputText");
        },

        // Mode and tool actions
        setSelectedMode: (selectedMode) =>
          set({ selectedMode }, false, "setSelectedMode"),

        setSelectedTool: (selectedTool, selectedToolCategory = null) =>
          set({ selectedTool, selectedToolCategory }, false, "setSelectedTool"),

        setSelectedToolCategory: (selectedToolCategory) =>
          set({ selectedToolCategory }, false, "setSelectedToolCategory"),

        clearToolSelection: () =>
          set(
            { selectedTool: null, selectedToolCategory: null },
            false,
            "clearToolSelection",
          ),

        // File management actions
        setUploadedFiles: (uploadedFiles) =>
          set({ uploadedFiles }, false, "setUploadedFiles"),

        addUploadedFile: (file) =>
          set(
            (state) => ({ uploadedFiles: [...state.uploadedFiles, file] }),
            false,
            "addUploadedFile",
          ),

        replaceUploadedFile: (tempId, file) =>
          set(
            (state) => ({
              uploadedFiles: state.uploadedFiles.map((f) =>
                f.id === tempId ? file : f,
              ),
            }),
            false,
            "replaceUploadedFile",
          ),

        removeUploadedFile: (fileId) =>
          set(
            (state) => ({
              uploadedFiles: state.uploadedFiles.filter((f) => f.id !== fileId),
              uploadedFileData: state.uploadedFileData.filter(
                (f) => f.fileId !== fileId,
              ),
            }),
            false,
            "removeUploadedFile",
          ),

        setUploadedFileData: (uploadedFileData) =>
          set({ uploadedFileData }, false, "setUploadedFileData"),

        addUploadedFileData: (data) =>
          set(
            (state) => ({
              uploadedFileData: [...state.uploadedFileData, data],
            }),
            false,
            "addUploadedFileData",
          ),

        removeUploadedFileData: (fileId) =>
          set(
            (state) => ({
              uploadedFileData: state.uploadedFileData.filter(
                (f) => f.fileId !== fileId,
              ),
            }),
            false,
            "removeUploadedFileData",
          ),

        clearAllFiles: () =>
          set(
            {
              uploadedFiles: [],
              uploadedFileData: [],
            },
            false,
            "clearAllFiles",
          ),

        // Selection actions
        selectWorkflow: (selectedWorkflow, options) =>
          set(
            {
              selectedWorkflow,
              workflowAutoSend: options?.autoSend ?? false,
            },
            false,
            "selectWorkflow",
          ),

        clearSelectedWorkflow: () =>
          set(
            { selectedWorkflow: null, workflowAutoSend: false },
            false,
            "clearSelectedWorkflow",
          ),

        selectCalendarEvent: (selectedCalendarEvent) =>
          set({ selectedCalendarEvent }, false, "selectCalendarEvent"),

        clearSelectedCalendarEvent: () =>
          set(
            { selectedCalendarEvent: null },
            false,
            "clearSelectedCalendarEvent",
          ),

        // Reply-to-message actions
        setReplyToMessage: (replyToMessage) =>
          set({ replyToMessage }, false, "setReplyToMessage"),

        clearReplyToMessage: () =>
          set({ replyToMessage: null }, false, "clearReplyToMessage"),

        // DEV-ONLY model selection actions
        setUseDefaultModels: (useDefaultModels) =>
          set({ useDefaultModels }, false, "setUseDefaultModels"),
        setCommsModel: (commsModel) =>
          set({ commsModel }, false, "setCommsModel"),
        setExecutorModel: (executorModel) =>
          set({ executorModel }, false, "setExecutorModel"),

        // Reset actions
        resetComposer: () => {
          set(initialState, false, "resetComposer");
        },
      }),
      {
        name: "composer-storage",
        version: COMPOSER_STORAGE_VERSION,
        storage: createJSONStorage(createDebouncedLocalStorage),
        partialize: partializeComposer,
        migrate: migrateComposerState,
        // Runs inside hydration, before the store binding exists, so it must
        // not reach for `useComposerStore`.
        merge: (persisted, current) => {
          forgetLegacySelections();
          return { ...current, ...(persisted as Partial<ComposerStore>) };
        },
      },
    ),
    {
      name: "composer-store",
      enabled: process.env.NODE_ENV === "development",
    },
  ),
);

// Selectors for easy access
export const usePendingPrompt = () =>
  useComposerStore((state) => state.pendingPrompt);

export const useAppendToInput = () =>
  useComposerStore((state) => state.appendToInput);

export const useInputText = () => useComposerStore((state) => state.inputText);

export const useHasInputText = () =>
  useComposerStore((state) => state.inputText.trim().length > 0);

export const useIsTyping = () =>
  useComposerStore((state) => state.inputText.length > 0);

export const useComposerTextActions = () =>
  useComposerStore(
    useShallow((state) => ({
      setInputText: state.setInputText,
      appendToInputText: state.appendToInputText,
      clearInputText: state.clearInputText,
      clearPendingPrompt: state.clearPendingPrompt,
      setPendingPrompt: state.setPendingPrompt,
    })),
  );

export const useComposerModeSelection = () =>
  useComposerStore(
    useShallow((state) => ({
      selectedMode: state.selectedMode,
      selectedTool: state.selectedTool,
      selectedToolCategory: state.selectedToolCategory,
      setSelectedMode: state.setSelectedMode,
      setSelectedTool: state.setSelectedTool,
      setSelectedToolCategory: state.setSelectedToolCategory,
      clearToolSelection: state.clearToolSelection,
    })),
  );

export const useComposerFiles = () =>
  useComposerStore(
    useShallow((state) => ({
      uploadedFiles: state.uploadedFiles,
      uploadedFileData: state.uploadedFileData,
      setUploadedFiles: state.setUploadedFiles,
      addUploadedFile: state.addUploadedFile,
      replaceUploadedFile: state.replaceUploadedFile,
      removeUploadedFile: state.removeUploadedFile,
      setUploadedFileData: state.setUploadedFileData,
      addUploadedFileData: state.addUploadedFileData,
      removeUploadedFileData: state.removeUploadedFileData,
      clearAllFiles: state.clearAllFiles,
    })),
  );

// True while any composer file is still uploading. Send is blocked until this
// clears so a message never goes out before its attachment finishes uploading.
export const useComposerIsUploading = () =>
  useComposerStore((state) =>
    state.uploadedFiles.some((file) => file.isUploading),
  );

export const useComposerModelSelection = () =>
  useComposerStore(
    useShallow((state) => ({
      useDefaultModels: state.useDefaultModels,
      commsModel: state.commsModel,
      executorModel: state.executorModel,
      setUseDefaultModels: state.setUseDefaultModels,
      setCommsModel: state.setCommsModel,
      setExecutorModel: state.setExecutorModel,
    })),
  );

export const useReplyToMessage = () =>
  useComposerStore(
    useShallow((state) => ({
      replyToMessage: state.replyToMessage,
      setReplyToMessage: state.setReplyToMessage,
      clearReplyToMessage: state.clearReplyToMessage,
    })),
  );

export const useSelectedWorkflow = () =>
  useComposerStore(
    useShallow((state) => ({
      selectedWorkflow: state.selectedWorkflow,
      workflowAutoSend: state.workflowAutoSend,
      selectWorkflow: state.selectWorkflow,
      clearSelectedWorkflow: state.clearSelectedWorkflow,
    })),
  );

export const useSelectedCalendarEvent = () =>
  useComposerStore(
    useShallow((state) => ({
      selectedCalendarEvent: state.selectedCalendarEvent,
      selectCalendarEvent: state.selectCalendarEvent,
      clearSelectedCalendarEvent: state.clearSelectedCalendarEvent,
    })),
  );
