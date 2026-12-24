import {
  FIELD_NAMES,
  heardFromOptions,
  isKnownNeed,
  isListedProfession,
  isRoleNeed,
  NEEDS_MAX_SELECTION,
  needOptionsFor,
  OTHER_NEED,
  OTHER_NEED_OPTION,
  OTHER_PROFESSION,
  professionOptions,
  ROLE_PHRASES,
} from "@gaia/shared/onboarding/questions";
import {
  canSubmitNeeds,
  isAtNeedsCap,
} from "@gaia/shared/onboarding/state/derive";
import type {
  Action,
  OnboardingState,
} from "@gaia/shared/onboarding/state/types";
import {
  type Dispatch,
  useContext,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { MainButton } from "@/ui/MainButton";
import { REACTIONS } from "../reactions";
import { RehearsalContext, useCue } from "../rehearsal";
import { useStage } from "../stage";
import { WORDS } from "../words";
import type { Writing } from "../writing";
import { AnswerChips, type AnswerOption, type Touch } from "./AnswerChips";
import { StepFrame } from "./StepFrame";

/** Long enough to see the answer light up and GAIA take it in. */
const ON_TO_NEXT_MS = 560;

export interface QuestionStepProps {
  titleTop: number;
  state: OnboardingState;
  dispatch: Dispatch<Action>;
}

/** Opens the message box while this is here. Its words go to `onSend`. */
function OwnWords({ initial, onSend, onLeave }: Writing) {
  const { write, stopWriting } = useStage();
  useLayoutEffect(
    () => write({ initial, onSend, onLeave }),
    [write, initial, onSend, onLeave],
  );
  useLayoutEffect(() => stopWriting, [stopWriting]);
  return null;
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

/** What's on your plate? Up to three, the two for their job first. */
export function NeedsStep({ titleTop, state, dispatch }: QuestionStepProps) {
  const { react, bringKeyboard } = useStage();
  const { selectedNeeds, otherNeed, otherNeedOpen } = state;
  const theirs = otherNeed.trim();
  const [isWriting, setIsWriting] = useState(false);
  const profession = state.responses[FIELD_NAMES.PROFESSION] ?? null;
  const rolePhrase = profession ? ROLE_PHRASES[profession] : undefined;
  const picked = new Set<string>([
    ...selectedNeeds,
    ...(theirs ? [OTHER_NEED] : []),
  ]);
  const isFull = isAtNeedsCap(state);
  const options: AnswerOption[] = [
    ...needOptionsFor(profession).map((option) => ({
      ...option,
      note:
        rolePhrase && isRoleNeed(option.value)
          ? `Personalised for you, since you're ${rolePhrase}`
          : undefined,
    })),
    theirs ? { ...OTHER_NEED_OPTION, label: theirs } : OTHER_NEED_OPTION,
  ];

  const dropTheirs = () => {
    if (otherNeedOpen) dispatch({ type: "toggleOtherNeed" });
  };
  const startWriting = () => {
    bringKeyboard();
    setIsWriting(true);
    react(REACTIONS.writing);
  };
  const pick = (value: string, touch?: Touch) => {
    if (picked.has(value)) {
      react(REACTIONS.needDropped, touch);
      if (isKnownNeed(value)) dispatch({ type: "toggleNeed", value });
      else dropTheirs();
      return;
    }
    if (isFull) {
      react(REACTIONS.needRefused, touch);
      return;
    }
    if (!isKnownNeed(value)) {
      startWriting();
      return;
    }
    react(REACTIONS.needPicked(value), touch);
    dispatch({ type: "toggleNeed", value });
  };
  const submit = () => {
    react(REACTIONS.needsSent);
    dispatch({ type: "submitNeeds" });
  };
  useCue("write", startWriting);
  useCue("continue", submit);

  return (
    <StepFrame
      titleTop={titleTop}
      title={WORDS.needs.title}
      footer={
        isWriting ? null : (
          <MainButton
            testID="onboarding-continue"
            label={WORDS.needs.go}
            detail={
              picked.size > 0
                ? WORDS.needs.count(picked.size, NEEDS_MAX_SELECTION)
                : undefined
            }
            isDisabled={!canSubmitNeeds(state)}
            onPress={submit}
          />
        )
      }
    >
      {/* Writing leaves only what they have: their picks fit above the keyboard. */}
      <AnswerChips
        label={WORDS.needs.title}
        isMultiple
        options={
          isWriting ? options.filter(({ value }) => picked.has(value)) : options
        }
        picked={picked}
        blockedReason={isFull ? WORDS.needs.full : undefined}
        onPick={pick}
      />
      {isWriting ? (
        <OwnWords
          onSend={(words) => {
            if (!otherNeedOpen) dispatch({ type: "toggleOtherNeed" });
            dispatch({ type: "setOtherNeed", value: words });
            setIsWriting(false);
          }}
          onLeave={() => {
            dropTheirs();
            setIsWriting(false);
          }}
        />
      ) : null}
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
