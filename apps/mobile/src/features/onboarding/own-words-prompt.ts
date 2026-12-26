import {
  OTHER_NEED_MAX_LENGTH,
  PROFESSION_MAX_LENGTH,
} from "@gaia/shared/onboarding/questions";

/** What the message box asks for. */
export interface OwnWordsPrompt {
  label: string;
  placeholder: string;
  maxLength: number;
}

const JOB: OwnWordsPrompt = {
  label: "Your job, in your words",
  placeholder: "What do you do?",
  maxLength: PROFESSION_MAX_LENGTH,
};
const NEED: OwnWordsPrompt = {
  label: "Something else, in your words",
  placeholder: "What else should I take over?",
  maxLength: OTHER_NEED_MAX_LENGTH,
};

/**
 * What the box would ask for at this question. Only the first two open it; from any later one
 * the way back leads to the second.
 */
export const ownWordsPromptAt = (questionIndex: number): OwnWordsPrompt =>
  questionIndex === 0 ? JOB : NEED;
