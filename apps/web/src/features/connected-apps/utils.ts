import type {
  ConnectedAppAccess,
  ConsentPromptResponse,
} from "@shared/api/generated";

export function allowsFor(
  prompt: ConsentPromptResponse,
  access: ConnectedAppAccess,
): string[] {
  return (
    prompt.access_levels.find((level) => level.access === access)?.allows ?? []
  );
}
