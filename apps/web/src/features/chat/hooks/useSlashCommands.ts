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
  toolName: string;
  category: string;
  categoryDisplayName: string;
}

// Cache prepared search fields and empty-query sort per tools array reference
// so switching chats never rebuilds the index.
const searchableCache = new WeakMap<ToolInfo[], SearchableTool[]>();
const sortedSuggestionsCache = new WeakMap<ToolInfo[], SlashCommandMatch[]>();

function getSearchableTools(tools: ToolInfo[]): SearchableTool[] {
  const existing = searchableCache.get(tools);
  if (existing) return existing;

  const prepared: SearchableTool[] = tools.map((tool) => ({
    tool,
    nameSpaced: tool.name.replace(/_/g, " ").toLowerCase(),
    toolName: tool.name.toLowerCase(),
    category: tool.category.toLowerCase(),
    categoryDisplayName: (
      tool.display_name?.replace(/_/g, " ") || tool.category.replace(/_/g, " ")
    ).toLowerCase(),
  }));
  searchableCache.set(tools, prepared);
  return prepared;
}

function scoreField(haystack: string, needle: string): number {
  if (!haystack) return 0;
  if (haystack === needle) return 100;
  if (haystack.startsWith(needle)) return 80;
  const idx = haystack.indexOf(needle);
  if (idx !== -1) {
    const prev = haystack[idx - 1];
    return prev === " " || prev === "_" || prev === "-" ? 65 : 50;
  }
  // Ordered character subsequence match (e.g. "sndml" -> "send mail")
  let qi = 0;
  let gaps = 0;
  for (let i = 0; i < haystack.length && qi < needle.length; i += 1) {
    if (haystack[i] === needle[qi]) qi += 1;
    else if (qi > 0) gaps += 1;
  }
  if (qi === needle.length && gaps <= needle.length * 3) {
    return Math.max(10, 35 - gaps);
  }
  return 0;
}

function searchSlashTools(
  tools: ToolInfo[],
  query: string,
): SlashCommandMatch[] {
  const needle = query.toLowerCase();
  const tokens = needle.split(/\s+/).filter(Boolean);
  const scored: { tool: ToolInfo; score: number }[] = [];

  for (const entry of getSearchableTools(tools)) {
    let best =
      scoreField(entry.nameSpaced, needle) * 4 +
      scoreField(entry.toolName, needle) * 2 +
      scoreField(entry.categoryDisplayName, needle) * 1.5 +
      scoreField(entry.category, needle);

    if (best === 0 && tokens.length > 1) {
      let tokenSum = 0;
      let allMatched = true;
      for (const token of tokens) {
        const s = Math.max(
          scoreField(entry.nameSpaced, token) * 4,
          scoreField(entry.toolName, token) * 2,
          scoreField(entry.categoryDisplayName, token) * 1.5,
          scoreField(entry.category, token),
        );
        if (s === 0) {
          allMatched = false;
          break;
        }
        tokenSum += s;
      }
      if (allMatched) best = tokenSum / tokens.length;
    }

    if (best > 0) scored.push({ tool: entry.tool, score: best });
  }

  scored.sort((a, b) => b.score - a.score);
  return scored.map(({ tool }) => ({ tool, matchedText: tool.name }));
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

      return searchSlashTools(tools, trimmed);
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
