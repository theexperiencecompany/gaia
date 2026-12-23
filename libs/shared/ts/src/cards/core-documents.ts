import type { MemoryDocType } from "../api/generated";

export const CORE_DOCUMENTS: {
  docType: MemoryDocType;
  fileName: string;
  description: string;
}[] = [
  {
    docType: "user_md",
    fileName: "user.md",
    description: "Who you are: identity, work, places, and routines",
  },
  {
    docType: "memory_md",
    fileName: "memory.md",
    description: "How GAIA assists you: tone, conventions, and preferences",
  },
  {
    docType: "agenda_md",
    fileName: "agenda.md",
    description: "Open loops: active projects, commitments, and deadlines",
  },
  {
    docType: "people_md",
    fileName: "people.md",
    description: "People in your life: names, roles, and key dates",
  },
];
