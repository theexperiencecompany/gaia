import type { OptionValue } from "@gaia/shared/onboarding/options.types";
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
import type {
  Action,
  OnboardingState,
} from "@gaia/shared/onboarding/state/types";
import type { Dispatch } from "react";
import { StyleSheet, Text } from "react-native";
import { colors, fonts } from "@/ui/theme";
import { OnboardingButton } from "./OnboardingButton";
import { OptionChips } from "./OptionChips";
import { OwnWordsField } from "./OwnWordsField";
import { Tray } from "./Tray";

interface AnswerProps {
  state: OnboardingState;
  dispatch: Dispatch<Action>;
}

/** Q1: a listed job answers at once; "Other" opens a line to say it in their words. */
function JobAnswer({ state: { draftChoice }, dispatch }: AnswerProps) {
  const isOther = draftChoice !== null && !isListedProfession(draftChoice);
  const typed = isOther && draftChoice !== OTHER_PROFESSION ? draftChoice : "";
  const answer = (value: string) =>
    dispatch({ type: "answer", field: FIELD_NAMES.PROFESSION, value });
  const submitTyped = () => {
    if (typed.trim()) answer(typed.trim());
  };
  return (
    <Tray
      footer={
        isOther ? (
          <OnboardingButton
            testID="onboarding-continue"
            label="Continue"
            isDisabled={!typed.trim()}
            onPress={submitTyped}
          />
        ) : null
      }
    >
      <OptionChips
        label="What do you do for work?"
        options={professionOptions}
        isPicked={(value) =>
          value === OTHER_PROFESSION ? isOther : value === draftChoice
        }
        onPick={(value) =>
          value === OTHER_PROFESSION
            ? dispatch({ type: "draftChoice", value: isOther ? null : value })
            : answer(value)
        }
      />
      {isOther ? (
        <OwnWordsField
          label="Your job, in your words"
          placeholder="What do you do?"
          maxLength={PROFESSION_MAX_LENGTH}
          value={typed}
          onChange={(text) =>
            dispatch({
              type: "draftChoice",
              value: text.trim() ? text : OTHER_PROFESSION,
            })
          }
          onSubmit={submitTyped}
        />
      ) : null}
    </Tray>
  );
}

/** Q2: up to three, the two for their job first. */
function NeedsAnswer({ state, dispatch }: AnswerProps) {
  const { selectedNeeds, otherNeed, otherNeedOpen } = state;
  const profession = state.responses[FIELD_NAMES.PROFESSION] ?? null;
  const rolePhrase = profession ? ROLE_PHRASES[profession] : undefined;
  const picksLeft =
    NEEDS_MAX_SELECTION - selectedNeeds.length - (otherNeedOpen ? 1 : 0);
  const canContinue = canSubmitNeeds(state);
  const submit = () => {
    if (canContinue) dispatch({ type: "submitNeeds" });
  };
  const pick = (value: OptionValue) => {
    if (value === OTHER_NEED) dispatch({ type: "toggleOtherNeed" });
    else if (isKnownNeed(value)) dispatch({ type: "toggleNeed", value });
  };
  return (
    <Tray
      footer={
        <>
          <Text style={styles.hint} testID="onboarding-needs-hint">
            {needsHint(picksLeft)}
          </Text>
          <OnboardingButton
            testID="onboarding-continue"
            label="Continue"
            isDisabled={!canContinue}
            onPress={submit}
          />
        </>
      }
    >
      <OptionChips
        label="What do you want off your plate first?"
        isMultiple
        options={[...needOptionsFor(profession), OTHER_NEED_OPTION]}
        isPicked={(value) =>
          value === OTHER_NEED
            ? otherNeedOpen
            : selectedNeeds.some((need) => need === value)
        }
        blockedReason={isAtNeedsCap(state) ? "Three picked already" : undefined}
        noteFor={(value) =>
          rolePhrase && isRoleNeed(value) && value !== OTHER_NEED
            ? `Personalised for you, since you're ${rolePhrase}`
            : undefined
        }
        onPick={pick}
      />
      {otherNeedOpen ? (
        <OwnWordsField
          label="Something else, in your words"
          placeholder="What else should I take over?"
          maxLength={OTHER_NEED_MAX_LENGTH}
          value={otherNeed}
          onChange={(value) => dispatch({ type: "setOtherNeed", value })}
          onSubmit={submit}
        />
      ) : null}
    </Tray>
  );
}

/** Q3: one tap. */
function HeardFromAnswer({ state: { draftChoice }, dispatch }: AnswerProps) {
  return (
    <Tray>
      <OptionChips
        label="Where did you hear about GAIA?"
        options={heardFromOptions}
        isPicked={(value) => value === draftChoice}
        onPick={(value) =>
          dispatch({ type: "answer", field: FIELD_NAMES.HEARD_FROM, value })
        }
      />
    </Tray>
  );
}

const ANSWERS = {
  [FIELD_NAMES.PROFESSION]: JobAnswer,
  [FIELD_NAMES.NEEDS]: NeedsAnswer,
  [FIELD_NAMES.HEARD_FROM]: HeardFromAnswer,
};

/** The answers to the question being asked. */
export function QuestionTray({ state, dispatch }: AnswerProps) {
  const question = questions[state.questionIndex];
  if (!question) return null;
  const Answer = ANSWERS[question.fieldName as keyof typeof ANSWERS];
  return <Answer key={question.id} state={state} dispatch={dispatch} />;
}

const styles = StyleSheet.create({
  hint: {
    alignSelf: "flex-end",
    color: colors.textSecondary,
    fontFamily: fonts.regular,
    fontSize: 13,
  },
});
