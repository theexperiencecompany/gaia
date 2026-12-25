import {
  FIELD_NAMES,
  isKnownNeed,
  isRoleNeed,
  NEEDS_MAX_SELECTION,
  needOptionsFor,
  OTHER_NEED,
  OTHER_NEED_OPTION,
  ROLE_PHRASES,
} from "@gaia/shared/onboarding/questions";
import {
  canSubmitNeeds,
  isAtNeedsCap,
} from "@gaia/shared/onboarding/state/derive";
import { useState } from "react";
import { MainButton } from "@/ui/MainButton";
import { REACTIONS } from "../reactions";
import { useCue } from "../rehearsal";
import { useStage } from "../stage";
import { WORDS } from "../words";
import { AnswerChips, type AnswerOption, type Touch } from "./AnswerChips";
import { OwnWords } from "./OwnWords";
import type { QuestionStepProps } from "./QuestionSteps";
import { StepFrame } from "./StepFrame";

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
