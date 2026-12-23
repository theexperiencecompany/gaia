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
import { Keyboard, Pressable, StyleSheet, Text, View } from "react-native";
import { RaisedButton } from "@/components/card-kit/raised-button";
import { Cancel01Icon } from "@/components/icons";
import { haptics } from "@/ui/haptics";
import { MessageBox, messageBoxButton, SendButton } from "@/ui/MessageBox";
import type { TextInputRef } from "@/ui/SearchField";
import { colors, fonts } from "@/ui/theme";
import { useCue, useMotion } from "../motion";
import {
  AnswerChips,
  type AnswerOption,
  BECOMES_MESSAGE_MS,
} from "./AnswerChips";
import { ConversationFooter, OWN_WORDS_FOOTER } from "./Conversation";

interface AnswersProps {
  state: OnboardingState;
  dispatch: Dispatch<Action>;
}

/** Let the chosen answer become the person's message, then send it. */
function useChoosing(send: (value: string) => void) {
  const { isStill, slowness } = useMotion();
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
  return { chosen, choose };
}

interface OwnWordsProps {
  label: string;
  placeholder: string;
  maxLength: number;
  initial?: string;
  onSend: (words: string) => void;
  /** Closed without sending. */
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
  const input = useRef<TextInputRef>(null);
  const isEmpty = !words.trim();
  const left = maxLength - words.length;
  const send = () => {
    if (!isEmpty) onSend(words.trim());
  };
  const close = () => {
    Keyboard.dismiss();
    onLeave();
  };

  // Losing focus says nothing about what they want. A keyboard put away with nothing written does.
  const whenPutAway = useEffectEvent(() => {
    if (isEmpty) onLeave();
  });
  useEffect(() => {
    let wasUp = false;
    const shown = Keyboard.addListener("keyboardDidShow", () => {
      wasUp = true;
    });
    const hidden = Keyboard.addListener("keyboardDidHide", () => {
      if (wasUp) whenPutAway();
    });
    return () => {
      shown.remove();
      hidden.remove();
    };
  }, []);

  useCue("type", setWords);
  useCue("send", send);
  useCue("hideKeyboard", () => Keyboard.dismiss());
  useCue("showKeyboard", () => input.current?.focus());

  return (
    <MessageBox
      inputRef={input}
      testID="onboarding-own-words"
      accessibilityLabel={label}
      value={words}
      onChangeText={setWords}
      placeholder={placeholder}
      maxLength={maxLength}
      returnKeyType="send"
      submitBehavior="submit"
      onSubmitEditing={send}
      autoFocus
      controls={
        <>
          <Pressable
            testID="onboarding-own-words-close"
            accessibilityRole="button"
            accessibilityLabel="Back to the answers"
            hitSlop={6}
            onPress={() => {
              haptics.tap();
              close();
            }}
            style={({ pressed }) => [
              messageBoxButton.round,
              pressed && messageBoxButton.pressed,
            ]}
          >
            <Cancel01Icon size={18} color={colors.textSecondary} />
          </Pressable>
          <Text style={styles.count}>
            {left <= COUNTER_WINDOW ? `${words.length}/${maxLength}` : ""}
          </Text>
          <SendButton
            testID="onboarding-own-words-send"
            isReady={!isEmpty}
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
    <ConversationFooter id={OWN_WORDS_FOOTER}>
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
  useCue("pick", choose);
  useCue("write", () => setIsWriting(true));
  if (isWriting)
    return (
      <OwnWords
        label="Your job, in your words"
        placeholder="What do you do?"
        maxLength={PROFESSION_MAX_LENGTH}
        initial={isTyped ? draftChoice : ""}
        onSend={(words) => {
          send(words);
          Keyboard.dismiss();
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
      chosen={chosen}
      onPick={(value) => {
        if (value === OTHER_PROFESSION) setIsWriting(true);
        else choose(value);
      }}
    />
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
    else setIsWriting(true);
  };
  useCue("pick", pick);
  useCue("write", () => setIsWriting(true));
  useCue("continue", () => leave("submit"));
  return (
    <>
      <AnswerChips
        label="What do you want off your plate first?"
        isMultiple
        options={
          // Writing leaves only what they have: the question and their picks fit above the keyboard.
          isWriting ? options.filter(({ value }) => picked.has(value)) : options
        }
        picked={picked}
        blockedReason={isAtNeedsCap(state) ? "Three picked already" : undefined}
        areLeaving={leaving !== null}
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
  useCue("pick", choose);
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
    textAlign: "right",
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
