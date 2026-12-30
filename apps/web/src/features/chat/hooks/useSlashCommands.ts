import Fuse from "fuse.js";
import { useCallback } from "react";

import type { ToolInfo } from "@/features/chat/api/toolsApi";
import { useToolsQuery } from "./useToolsQuery";

export interface SlashCommandMatch {
  tool: ToolInfo;
  matchedText: string;
}

export interface UseSlashCommandsReturn {
  tools: ToolInfo[];
  isLoadingTools: boolean;
  error: string | null;
  detectSlashCommand: (
    text: string,
    cursorPosition: number,
  ) => {
    isSlashCommand: boolean;
    query: string;
    matches: SlashCommandMatch[];
    commandStart: number;
    commandEnd: number;
  };
  getSlashCommandSuggestions: (query: string) => SlashCommandMatch[];
  getAllTools: () => ToolInfo[];
}

interface SearchableTool {
  tool: ToolInfo;
  nameSpaced: string;
  category: string;
  categoryDisplayName: string;
}

// Cache the Fuse index and empty-query sort per tools array reference so
// switching chats never rebuilds the fuzzy search index from scratch.
const fuseCache = new WeakMap<ToolInfo[], Fuse<SearchableTool>>();
const sortedSuggestionsCache = new WeakMap<ToolInfo[], SlashCommandMatch[]>();

function getFuseForTools(tools: ToolInfo[]): Fuse<SearchableTool> {
  const existing = fuseCache.get(tools);
  if (existing) return existing;

  const searchableTools: SearchableTool[] = tools.map((tool) => ({
    tool,
    nameSpaced: tool.name.replace(/_/g, " "),
    category: tool.category,
    categoryDisplayName:
      tool.display_name?.replace(/_/g, " ") || tool.category.replace(/_/g, " "),
  }));

  const instance = new Fuse(searchableTools, {
    keys: [
      { name: "nameSpaced", weight: 4 },
      { name: "tool.name", weight: 2 },
      { name: "categoryDisplayName", weight: 1.5 },
      { name: "category", weight: 1 },
    ],
    threshold: 0.35,
    distance: 100,
    includeScore: true,
    minMatchCharLength: 1,
    ignoreLocation: true,
    useExtendedSearch: false,
    shouldSort: true,
    findAllMatches: true,
  });
  fuseCache.set(tools, instance);
  return instance;
}

function getAllSortedSuggestions(tools: ToolInfo[]): SlashCommandMatch[] {
  const existing = sortedSuggestionsCache.get(tools);
  if (existing) return existing;

  const sorted = tools
    .map((tool) => ({
      tool,
      matchedText: tool.name,
    }))
    .sort((a, b) => {
      if (a.tool.locked !== b.tool.locked) {
        return a.tool.locked ? 1 : -1;
      }
      if (a.tool.category !== b.tool.category) {
        return a.tool.category.localeCompare(b.tool.category);
      }
      return a.tool.name.localeCompare(b.tool.name);
    });
  sortedSuggestionsCache.set(tools, sorted);
  return sorted;
}

export const useSlashCommands = (): UseSlashCommandsReturn => {
  // Use React Query hook for fetching tools with caching
  const { tools, isLoading: isLoadingTools, error } = useToolsQuery();

  const getSlashCommandSuggestions = useCallback(
    (query: string): SlashCommandMatch[] => {
      const trimmed = query.trim();
      if (!trimmed) {
        return getAllSortedSuggestions(tools);
      }

      const results = getFuseForTools(tools).search(trimmed);
      return results.map((result) => ({
        tool: result.item.tool,
        matchedText: result.item.tool.name,
      }));
    },
    [tools],
  );

  const detectSlashCommand = useCallback(
    (text: string, cursorPosition: number) => {
      // Find the last slash before the cursor position
      const textBeforeCursor = text.substring(0, cursorPosition);
      const lastSlashIndex = textBeforeCursor.lastIndexOf("/");

      // Check if this is a potential slash command
      if (lastSlashIndex === -1) {
        return {
          isSlashCommand: false,
          query: "",
          matches: [],
          commandStart: -1,
          commandEnd: -1,
        };
      }

      // Check if the slash is at the beginning of the text or preceded by whitespace
      const charBeforeSlash =
        lastSlashIndex > 0 ? text[lastSlashIndex - 1] : " ";
      const isValidSlashPosition =
        lastSlashIndex === 0 || /\s/.test(charBeforeSlash);

      if (!isValidSlashPosition) {
        return {
          isSlashCommand: false,
          query: "",
          matches: [],
          commandStart: -1,
          commandEnd: -1,
        };
      }

      // Check if there's a space immediately after the slash
      const textAfterSlash = text.substring(lastSlashIndex + 1);
      if (textAfterSlash.startsWith(" ")) {
        return {
          isSlashCommand: false,
          query: "",
          matches: [],
          commandStart: -1,
          commandEnd: -1,
        };
      }

      // Find the end of the potential command - extend to next slash or end of text to allow spaces after words
      const nextSlashIndex = textAfterSlash.indexOf("/");
      const commandEnd =
        nextSlashIndex === -1
          ? text.length
          : lastSlashIndex + 1 + nextSlashIndex;

      // Only consider it a slash command if cursor is within the command
      if (cursorPosition > commandEnd) {
        return {
          isSlashCommand: false,
          query: "",
          matches: [],
          commandStart: -1,
          commandEnd: -1,
        };
      }

      const query = text.substring(lastSlashIndex + 1, cursorPosition);
      const matches = getSlashCommandSuggestions(query);

      return {
        isSlashCommand: true,
        query,
        matches,
        commandStart: lastSlashIndex,
        commandEnd,
      };
    },
    [getSlashCommandSuggestions],
  );

  const getAllTools = useCallback(() => {
    return tools;
  }, [tools]);

  return {
    tools,
    isLoadingTools,
    error: error || null,
    detectSlashCommand,
    getSlashCommandSuggestions,
    getAllTools,
  };
};
