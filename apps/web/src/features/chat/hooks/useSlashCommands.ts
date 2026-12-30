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

function withinOneEdit(a: string, b: string): boolean {
  const diff = Math.abs(a.length - b.length);
  if (diff > 1) return false;
  let i = 0;
  let j = 0;
  let edits = 0;
  while (i < a.length && j < b.length) {
    if (a[i] === b[j]) {
      i += 1;
      j += 1;
      continue;
    }
    edits += 1;
    if (edits > 1) return false;
    if (a.length > b.length) i += 1;
    else if (b.length > a.length) j += 1;
    else {
      i += 1;
      j += 1;
    }
  }
  return edits + (a.length - i) + (b.length - j) <= 1;
}

function scoreSubsequence(haystack: string, needle: string): number {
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

function scoreField(haystack: string, needle: string): number {
  if (!haystack) return 0;
  if (haystack === needle) return 100;
  if (haystack.startsWith(needle)) return 80;
  const idx = haystack.indexOf(needle);
  if (idx !== -1) {
    const prev = haystack[idx - 1];
    return prev === " " || prev === "_" || prev === "-" ? 65 : 50;
  }
  const subseq = scoreSubsequence(haystack, needle);
  if (subseq > 0) return subseq;
  if (needle.length >= 4) {
    const words = haystack.split(/[\s_-]+/);
    if (words.some((word) => word.length >= 3 && withinOneEdit(word, needle))) {
      return 20;
    }
  }
  return 0;
}

function scoreEntry(entry: SearchableTool, needle: string): number {
  return (
    scoreField(entry.nameSpaced, needle) * 4 +
    scoreField(entry.toolName, needle) * 2 +
    scoreField(entry.categoryDisplayName, needle) * 1.5 +
    scoreField(entry.category, needle)
  );
}

function scoreTokenBest(entry: SearchableTool, token: string): number {
  return Math.max(
    scoreField(entry.nameSpaced, token) * 4,
    scoreField(entry.toolName, token) * 2,
    scoreField(entry.categoryDisplayName, token) * 1.5,
    scoreField(entry.category, token),
  );
}

function scoreAllTokens(entry: SearchableTool, tokens: string[]): number {
  let sum = 0;
  for (const token of tokens) {
    const score = scoreTokenBest(entry, token);
    if (score === 0) return 0;
    sum += score;
  }
  return sum / tokens.length;
}

export function searchSlashTools(
  tools: ToolInfo[],
  query: string,
): SlashCommandMatch[] {
  const needle = query.toLowerCase();
  const tokens = needle.split(/\s+/).filter(Boolean);
  const scored: { tool: ToolInfo; score: number }[] = [];

  for (const entry of getSearchableTools(tools)) {
    const direct = scoreEntry(entry, needle);
    const best =
      direct > 0 || tokens.length <= 1 ? direct : scoreAllTokens(entry, tokens);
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
