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
import {
  type Dispatch,
  useEffect,
  useEffectEvent,
  useRef,
  useState,
} from "react";
import { Keyboard, StyleSheet, Text, View } from "react-native";
import { useReducedMotion } from "react-native-reanimated";
import { RaisedButton } from "@/components/card-kit/raised-button";
import { MessageBox, SendButton } from "@/ui/MessageBox";
import { colors, fonts } from "@/ui/theme";
import { useRehearsal } from "../motion";
import {
  AnswerChips,
  type AnswerOption,
  BECOMES_MESSAGE_MS,
} from "./AnswerChips";
import { ConversationFooter } from "./Conversation";

interface AnswersProps {
  state: OnboardingState;
  dispatch: Dispatch<Action>;
}

/** Let the chosen answer become the person's message, then send it. */
function useChoosing(send: (value: string) => void) {
  const isStill = useReducedMotion();
  const { slowness, pick } = useRehearsal();
  const [chosen, setChosen] = useState<string | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  useEffect(() => () => clearTimeout(timer.current), []);
  const choose = (value: string) => {
    if (chosen !== null) return;
    if (isStill) {
      send(value);
      return;
    }
    setChosen(value);
    timer.current = setTimeout(
      () => send(value),
      BECOMES_MESSAGE_MS * slowness,
    );
  };
  const pickItself = useEffectEvent(() => {
    if (pick) choose(pick);
  });
  useEffect(() => {
    const wait = setTimeout(pickItself, 2_000);
    return () => clearTimeout(wait);
  }, []);
  return { chosen, choose };
}

interface OwnWordsProps {
  label: string;
  placeholder: string;
  maxLength: number;
  initial?: string;
  onSend: (words: string) => void;
  /** Left without writing anything. */
  onLeave: () => void;
}

const COUNTER_WINDOW = 10;

/** Holds what is being written, so a keystroke redraws only the box. */
function OwnWordsBox({
  label,
  placeholder,
  maxLength,
  initial = "",
  onSend,
  onLeave,
}: OwnWordsProps) {
  const [words, setWords] = useState(initial);
  const left = maxLength - words.length;
  const send = () => {
    if (words.trim()) onSend(words.trim());
  };
  return (
    <MessageBox
      testID="onboarding-own-words"
      accessibilityLabel={label}
      value={words}
      onChangeText={setWords}
      placeholder={placeholder}
      maxLength={maxLength}
      returnKeyType="send"
      submitBehavior="submit"
      onSubmitEditing={send}
      onBlur={() => {
        if (!words.trim()) onLeave();
      }}
      autoFocus
      controls={
        <>
          <Text style={styles.count}>
            {left <= COUNTER_WINDOW ? `${words.length}/${maxLength}` : ""}
          </Text>
          <SendButton
            testID="onboarding-own-words-send"
            isReady={!!words.trim()}
            onPress={send}
          />
        </>
      }
    />
  );
}

/** An answer the list does not have, written where messages to GAIA are written. */
function OwnWords(props: OwnWordsProps) {
  return (
    <ConversationFooter id="own-words">
      <OwnWordsBox {...props} />
    </ConversationFooter>
  );
}

/** Q1: one tap, or "Other" in their words. */
function JobAnswers({ state: { draftChoice }, dispatch }: AnswersProps) {
  const isTyped =
    draftChoice !== null &&
    draftChoice !== OTHER_PROFESSION &&
    !isListedProfession(draftChoice);
  const [isWriting, setIsWriting] = useState(draftChoice === OTHER_PROFESSION);
  const send = (value: string) =>
    dispatch({ type: "answer", field: FIELD_NAMES.PROFESSION, value });
  const { chosen, choose } = useChoosing(send);
  const options: AnswerOption[] = professionOptions
    .filter(({ value }) => !(isWriting && value === OTHER_PROFESSION))
    .map((option) =>
      option.value === OTHER_PROFESSION && isTyped
        ? { value: option.value, label: draftChoice }
        : option,
    );
  return (
    <>
      <AnswerChips
        label="What do you do for work?"
        options={options}
        picked={new Set([isTyped ? OTHER_PROFESSION : (draftChoice ?? "")])}
        chosen={chosen}
        onPick={(value) => {
          if (value === OTHER_PROFESSION) setIsWriting(true);
          else {
            Keyboard.dismiss();
            choose(value);
          }
        }}
      />
      {isWriting && chosen === null ? (
        <OwnWords
          label="Your job, in your words"
          placeholder="What do you do?"
          maxLength={PROFESSION_MAX_LENGTH}
          initial={isTyped ? draftChoice : ""}
          onSend={(words) => {
            Keyboard.dismiss();
            send(words);
          }}
          onLeave={() => setIsWriting(false)}
        />
      ) : null}
    </>
  );
}

/** Q2: up to three, the two for their job first. */
function NeedsAnswers({ state, dispatch }: AnswersProps) {
  const { selectedNeeds, otherNeed, otherNeedOpen } = state;
  const theirs = otherNeed.trim();
  const [isWriting, setIsWriting] = useState(otherNeedOpen && !theirs);
  const profession = state.responses[FIELD_NAMES.PROFESSION] ?? null;
  const rolePhrase = profession ? ROLE_PHRASES[profession] : undefined;
  const hasTheirs = theirs !== "";
  const picksLeft =
    NEEDS_MAX_SELECTION - selectedNeeds.length - (hasTheirs ? 1 : 0);
  const { chosen: leaving, choose: leave } = useChoosing(() =>
    dispatch({ type: "submitNeeds" }),
  );

  const options: AnswerOption[] = [
    ...needOptionsFor(profession).map((option) => ({
      ...option,
      note:
        rolePhrase && isRoleNeed(option.value)
          ? `Personalised for you, since you're ${rolePhrase}`
          : undefined,
    })),
    ...(isWriting
      ? []
      : [
          hasTheirs
            ? { ...OTHER_NEED_OPTION, label: theirs }
            : OTHER_NEED_OPTION,
        ]),
  ];
  const dropTheirs = () => {
    if (otherNeedOpen) dispatch({ type: "toggleOtherNeed" });
  };
  return (
    <>
      <AnswerChips
        label="What do you want off your plate first?"
        isMultiple
        options={options}
        picked={new Set([...selectedNeeds, ...(hasTheirs ? [OTHER_NEED] : [])])}
        blockedReason={isAtNeedsCap(state) ? "Three picked already" : undefined}
        areLeaving={leaving !== null}
        onPick={(value) => {
          if (isKnownNeed(value)) dispatch({ type: "toggleNeed", value });
          else if (hasTheirs) dropTheirs();
          else setIsWriting(true);
        }}
      />
      {isWriting ? (
        <OwnWords
          label="Something else, in your words"
          placeholder="What else should I take over?"
          maxLength={OTHER_NEED_MAX_LENGTH}
          onSend={(words) => {
            if (!otherNeedOpen) dispatch({ type: "toggleOtherNeed" });
            dispatch({ type: "setOtherNeed", value: words });
            setIsWriting(false);
            Keyboard.dismiss();
          }}
          onLeave={() => {
            dropTheirs();
            setIsWriting(false);
          }}
        />
      ) : null}
      {!isWriting && leaving === null && canSubmitNeeds(state) ? (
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
              onPress={() => leave("submit")}
            />
          </View>
        </ConversationFooter>
      ) : null}
    </>
  );
}

/** Q3: one tap. */
function SourceAnswers({ state: { draftChoice }, dispatch }: AnswersProps) {
  const { chosen, choose } = useChoosing((value) =>
    dispatch({ type: "answer", field: FIELD_NAMES.HEARD_FROM, value }),
  );
  return (
    <AnswerChips
      label="Where did you hear about GAIA?"
      options={heardFromOptions}
      picked={new Set(draftChoice ? [draftChoice] : [])}
      chosen={chosen}
      onPick={choose}
    />
  );
}

const ANSWERS = [JobAnswers, NeedsAnswers, SourceAnswers];

/** The person's turn at the question being asked. */
export function QuestionAnswers({ state, dispatch }: AnswersProps) {
  const question = questions[state.questionIndex];
  const Answers = ANSWERS[state.questionIndex];
  if (!question || !Answers) return null;
  return <Answers key={question.id} state={state} dispatch={dispatch} />;
}

const styles = StyleSheet.create({
  count: {
    flex: 1,
    paddingLeft: 8,
    color: colors.textSecondary,
    fontFamily: fonts.regular,
    fontSize: 13,
    fontVariant: ["tabular-nums"],
  },
  continue: { gap: 10 },
  hint: {
    color: colors.textSecondary,
    fontFamily: fonts.regular,
    fontSize: 13,
    textAlign: "center",
  },
});
