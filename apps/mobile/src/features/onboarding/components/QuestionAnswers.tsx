import {
  FIELD_NAMES,
  heardFromOptions,
  isKnownNeed,
  isListedProfession,
  isRoleNeed,
  NEEDS_MAX_SELECTION,
  needOptionsFor,
  needsHint,
  OTHER_NEED,
  OTHER_NEED_MAX_LENGTH,
  OTHER_NEED_OPTION,
  OTHER_PROFESSION,
  PROFESSION_MAX_LENGTH,
  professionOptions,
  questions,
  ROLE_PHRASES,
} from "@gaia/shared/onboarding/questions";
import {
  canSubmitNeeds,
  isAtNeedsCap,
} from "@gaia/shared/onboarding/state/derive";
import { questionRevealKey } from "@gaia/shared/onboarding/state/paceStore";
import type {
  Action,
  OnboardingState,
} from "@gaia/shared/onboarding/state/types";
import { type Dispatch, useLayoutEffect, useState } from "react";
import { StyleSheet, Text, View } from "react-native";
import { RaisedButton } from "@/components/card-kit/raised-button";
import { colors, fonts } from "@/ui/theme";
import { useFooterPlace } from "../hooks/useFooterPlace";
import { usePaceDone } from "../hooks/usePaceDone";
import { useCue } from "../rehearsal";
import type { Writing } from "../thread-context";
import type { Takeoff } from "./AnswerBubble";
import { AnswerChips, type AnswerOption } from "./AnswerChips";
import { ConversationFooter } from "./ConversationFooter";

interface AnswersProps {
  state: OnboardingState;
  dispatch: Dispatch<Action>;
  /** An answer was tapped here, and is about to be their message. */
  onTakeoff: (from?: Takeoff) => void;
}

/** Opens the message box while this is here. Its words go to `onSend`. */
function OwnWords(writing: Writing) {
  const { write, stopWriting } = useFooterPlace();
  const { label, placeholder, maxLength, initial, onSend, onLeave } = writing;
  useLayoutEffect(
    () => write({ label, placeholder, maxLength, initial, onSend, onLeave }),
    [write, label, placeholder, maxLength, initial, onSend, onLeave],
  );
  useLayoutEffect(() => stopWriting, [stopWriting]);
  return null;
}

/** Q1: one tap, or "Other" in their words. */
function JobAnswers({
  state: { draftChoice },
  dispatch,
  onTakeoff,
}: AnswersProps) {
  const isTyped =
    draftChoice !== null &&
    draftChoice !== OTHER_PROFESSION &&
    !isListedProfession(draftChoice);
  const [isWriting, setIsWriting] = useState(draftChoice === OTHER_PROFESSION);
  const send = (value: string) =>
    dispatch({ type: "answer", field: FIELD_NAMES.PROFESSION, value });
  const { bringKeyboard } = useFooterPlace();
  const startWriting = () => {
    bringKeyboard();
    setIsWriting(true);
  };
  useCue("write", startWriting);
  if (isWriting)
    return (
      <OwnWords
        label="Your job, in your words"
        placeholder="What do you do?"
        maxLength={PROFESSION_MAX_LENGTH}
        initial={isTyped ? draftChoice : ""}
        onSend={(words) => {
          onTakeoff();
          send(words);
        }}
        onLeave={() => setIsWriting(false)}
      />
    );
  const options: AnswerOption[] = professionOptions.map((option) =>
    option.value === OTHER_PROFESSION && isTyped
      ? { value: option.value, label: draftChoice }
      : option,
  );
  const listedPick = draftChoice === OTHER_PROFESSION ? null : draftChoice;
  const picked = isTyped ? OTHER_PROFESSION : listedPick;
  return (
    <AnswerChips
      label="What do you do for work?"
      options={options}
      picked={new Set(picked ? [picked] : [])}
      onPick={(value, from) => {
        if (value === OTHER_PROFESSION) {
          startWriting();
          return;
        }
        onTakeoff(from);
        send(value);
      }}
    />
  );
}

/** Q2: up to three, the two for their job first. */
function NeedsAnswers({ state, dispatch, onTakeoff }: AnswersProps) {
  const { selectedNeeds, otherNeed, otherNeedOpen } = state;
  const theirs = otherNeed.trim();
  const [isWriting, setIsWriting] = useState(otherNeedOpen && !theirs);
  /** Coming back from the box, the answers arrive again, all together. */
  const [arrivals, setArrivals] = useState(0);
  const stopWriting = () => {
    setIsWriting(false);
    setArrivals(arrivals + 1);
  };
  const profession = state.responses[FIELD_NAMES.PROFESSION] ?? null;
  const rolePhrase = profession ? ROLE_PHRASES[profession] : undefined;
  const hasTheirs = theirs !== "";
  const picksLeft =
    NEEDS_MAX_SELECTION - selectedNeeds.length - (hasTheirs ? 1 : 0);
  const submit = () => {
    onTakeoff();
    dispatch({ type: "submitNeeds" });
  };

  const dropTheirs = () => {
    if (otherNeedOpen) dispatch({ type: "toggleOtherNeed" });
  };
  const picked = new Set([
    ...selectedNeeds,
    ...(hasTheirs ? [OTHER_NEED] : []),
  ]);
  const options: AnswerOption[] = [
    ...needOptionsFor(profession).map((option) => ({
      ...option,
      note:
        rolePhrase && isRoleNeed(option.value)
          ? `Personalised for you, since you're ${rolePhrase}`
          : undefined,
    })),
    hasTheirs ? { ...OTHER_NEED_OPTION, label: theirs } : OTHER_NEED_OPTION,
  ];
  const pick = (value: string) => {
    if (isKnownNeed(value)) dispatch({ type: "toggleNeed", value });
    else if (hasTheirs) dropTheirs();
    else startWriting();
  };
  const { bringKeyboard } = useFooterPlace();
  const startWriting = () => {
    bringKeyboard();
    setIsWriting(true);
  };
  useCue("write", startWriting);
  useCue("continue", submit);
  return (
    <>
      <AnswerChips
        key={arrivals}
        isAside={isWriting}
        label="What do you want off your plate first?"
        isMultiple
        options={
          // Writing leaves only what they have: the question and their picks fit above the keyboard.
          isWriting ? options.filter(({ value }) => picked.has(value)) : options
        }
        picked={picked}
        blockedReason={isAtNeedsCap(state) ? "Three picked already" : undefined}
        onPick={pick}
      />
      {isWriting ? (
        <OwnWords
          label="Something else, in your words"
          placeholder="What else should I take over?"
          maxLength={OTHER_NEED_MAX_LENGTH}
          onSend={(words) => {
            if (!otherNeedOpen) dispatch({ type: "toggleOtherNeed" });
            dispatch({ type: "setOtherNeed", value: words });
            stopWriting();
          }}
          onLeave={() => {
            dropTheirs();
            stopWriting();
          }}
        />
      ) : null}
      {!isWriting && canSubmitNeeds(state) ? (
        <ConversationFooter id="continue">
          <View style={styles.continue}>
            {picksLeft === 0 ? (
              <Text style={styles.hint}>{needsHint(0)}</Text>
            ) : null}
            <RaisedButton
              isWide
              testID="onboarding-continue"
              label="Continue"
              detail={picksLeft > 0 ? needsHint(picksLeft) : undefined}
              onPress={submit}
            />
          </View>
        </ConversationFooter>
      ) : null}
    </>
  );
}

/** Q3: one tap. */
function SourceAnswers({
  state: { draftChoice },
  dispatch,
  onTakeoff,
}: AnswersProps) {
  return (
    <AnswerChips
      label="Where did you hear about GAIA?"
      options={heardFromOptions}
      picked={new Set(draftChoice ? [draftChoice] : [])}
      onPick={(value, from) => {
        onTakeoff(from);
        dispatch({ type: "answer", field: FIELD_NAMES.HEARD_FROM, value });
      }}
    />
  );
}

const ANSWERS = [JobAnswers, NeedsAnswers, SourceAnswers];

/** The person's turn at the question being asked, once GAIA has asked it. */
export function QuestionAnswers(props: AnswersProps) {
  const { questionIndex } = props.state;
  const question = questions[questionIndex];
  const Answers = ANSWERS[questionIndex];
  const isAsked = usePaceDone(questionRevealKey(question?.id ?? ""));
  if (!question || !Answers || !isAsked) return null;
  return <Answers key={question.id} {...props} />;
}

const styles = StyleSheet.create({
  continue: { gap: 10 },
  hint: {
    color: colors.textSecondary,
    fontFamily: fonts.regular,
    fontSize: 13,
    textAlign: "center",
  },
});
