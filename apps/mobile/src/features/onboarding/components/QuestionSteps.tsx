import {
  FIELD_NAMES,
  heardFromOptions,
  isListedProfession,
  OTHER_PROFESSION,
  professionOptions,
} from "@gaia/shared/onboarding/questions";
import type {
  Action,
  OnboardingState,
} from "@gaia/shared/onboarding/state/types";
import { type Dispatch, useContext, useEffect, useRef, useState } from "react";
import { REACTIONS } from "../reactions";
import { RehearsalContext, useCue } from "../rehearsal";
import { useStage } from "../stage";
import { WORDS } from "../words";
import { AnswerChips, type Touch } from "./AnswerChips";
import { OwnWords } from "./OwnWords";
import { StepFrame } from "./StepFrame";

/** Long enough to see the answer light up and GAIA take it in. */
const ON_TO_NEXT_MS = 560;

export interface QuestionStepProps {
  titleTop: number;
  state: OnboardingState;
  dispatch: Dispatch<Action>;
}

/** One answer is enough: it lights up, GAIA takes it in, and the next question comes. */
function useOneAnswer(onAnswer: (value: string) => void) {
  const { slowness } = useContext(RehearsalContext);
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  useEffect(() => () => clearTimeout(timer.current), []);
  return (value: string) => {
    clearTimeout(timer.current);
    timer.current = setTimeout(() => onAnswer(value), ON_TO_NEXT_MS * slowness);
  };
}

/** What do you do? One tap, or "Other" in their words. */
export function JobStep({
  titleTop,
  state: { draftChoice },
  dispatch,
}: QuestionStepProps) {
  const { react, bringKeyboard } = useStage();
  const isTyped =
    draftChoice !== null &&
    draftChoice !== OTHER_PROFESSION &&
    !isListedProfession(draftChoice);
  const [isWriting, setIsWriting] = useState(false);
  const send = (value: string) =>
    dispatch({ type: "answer", field: FIELD_NAMES.PROFESSION, value });
  const goOn = useOneAnswer(send);
  const startWriting = () => {
    bringKeyboard();
    setIsWriting(true);
    react(REACTIONS.writing);
  };
  useCue("write", startWriting);
  const pick = (value: string, touch?: Touch) => {
    if (value === OTHER_PROFESSION) {
      startWriting();
      return;
    }
    dispatch({ type: "draftChoice", value });
    react(REACTIONS.job, touch);
    goOn(value);
  };
  return (
    <StepFrame titleTop={titleTop} title={WORDS.job.title}>
      {isWriting ? (
        <OwnWords
          initial={isTyped ? draftChoice : undefined}
          onSend={(words) => {
            react(REACTIONS.job);
            send(words);
          }}
          onLeave={() => setIsWriting(false)}
        />
      ) : (
        <AnswerChips
          label={WORDS.job.title}
          options={professionOptions.map((option) =>
            isTyped && option.value === OTHER_PROFESSION
              ? { ...option, label: draftChoice }
              : option,
          )}
          picked={
            new Set(
              draftChoice ? [isTyped ? OTHER_PROFESSION : draftChoice] : [],
            )
          }
          onPick={pick}
        />
      )}
    </StepFrame>
  );
}

/** How did you find me? One tap. */
export function SourceStep({
  titleTop,
  state: { draftChoice },
  dispatch,
}: QuestionStepProps) {
  const { react } = useStage();
  const goOn = useOneAnswer((value) =>
    dispatch({ type: "answer", field: FIELD_NAMES.HEARD_FROM, value }),
  );
  return (
    <StepFrame titleTop={titleTop} title={WORDS.source.title}>
      <AnswerChips
        label={WORDS.source.title}
        options={heardFromOptions}
        picked={new Set(draftChoice ? [draftChoice] : [])}
        onPick={(value, touch) => {
          dispatch({ type: "draftChoice", value });
          react(REACTIONS.source(value), touch);
          goOn(value);
        }}
      />
    </StepFrame>
  );
}
