/**
 * The user's side of the onboarding questions: a right-aligned row of
 * tinted icon chips where their reply bubble will land, plus Continue. Three
 * modes via a discriminated union:
 * - `profession`: Q1's single-select (picking one replaces the current pick).
 * - `needs`: Q2's multi-select.
 * - `heardFrom`: Q3's single-select, no free text.
 * Either way the answer is only committed when Continue is pressed. Q1 and
 * Q2 end in a catch-all chip that opens a small text field, so an answer the
 * list does not have is still their own words.
 */

import { Description, FieldError, Input, TextField } from "@heroui/react";
import { memo } from "react";
import { inputVariants } from "@/components/shared/controlVariants";
import {
  heardFromOptions,
  isListedProfession,
  isRoleNeed,
  NEEDS_MAX_SELECTION,
  needOptionsFor,
  needsHint,
  type OnboardingNeed,
  OTHER_NEED,
  OTHER_NEED_MAX_LENGTH,
  OTHER_NEED_OPTION,
  OTHER_PROFESSION,
  PROFESSION_MAX_LENGTH,
  professionOptions,
  ROLE_PHRASES,
} from "../constants";
import { OnboardingCTAButton } from "./OnboardingCTAButton";
import { OptionChips } from "./OptionChips";

interface ProfessionModeProps {
  mode: "profession";
  draftChoice: string | null;
  onSelectProfession: (value: string) => void;
  onContinue: () => void;
}

interface NeedsModeProps {
  mode: "needs";
  /** The Q1 answer; a listed role unlocks its two personalised chips. */
  profession: string | null;
  selectedNeeds: OnboardingNeed[];
  otherNeed: string;
  /** Whether "Something else" is open. Owned by the onboarding state. */
  otherOpen: boolean;
  /** Whether every pick is spent — read from the state, never recomputed here. */
  atCap: boolean;
  canContinue: boolean;
  onToggleNeed: (value: string) => void;
  onToggleOtherNeed: () => void;
  onOtherNeedChange: (value: string) => void;
  onContinue: () => void;
}

interface HeardFromModeProps {
  mode: "heardFrom";
  draftChoice: string | null;
  onSelect: (value: string) => void;
  onContinue: () => void;
}

export type OnboardingInputProps =
  | ProfessionModeProps
  | NeedsModeProps
  | HeardFromModeProps;

function OnboardingInputImpl(props: OnboardingInputProps) {
  if (props.mode === "needs") return <NeedsInput {...props} />;
  if (props.mode === "heardFrom") return <HeardFromInput {...props} />;
  return <ProfessionInput {...props} />;
}

export const OnboardingInput = memo(OnboardingInputImpl);

const REPLY_WRAPPER_CLASS =
  "ml-auto flex w-full max-w-xl flex-col items-end gap-3 pt-3";

function ProfessionInput({
  draftChoice,
  onSelectProfession,
  onContinue,
}: ProfessionModeProps) {
  // "Other" is a chip and a text field: the chip opens the field, and whatever
  // is typed becomes the draft, so a job the list does not have is still
  // their own words rather than a compromise chip.
  const isOther = draftChoice !== null && !isListedProfession(draftChoice);
  const customText =
    isOther && draftChoice !== OTHER_PROFESSION ? draftChoice : "";

  return (
    <div className={REPLY_WRAPPER_CLASS}>
      <OptionChips
        label="What do you do for work?"
        options={professionOptions}
        isSelected={(value) =>
          value === OTHER_PROFESSION ? isOther : value === draftChoice
        }
        onSelect={onSelectProfession}
      />
      {isOther && (
        <OwnWordsInput
          label="Your job, in your words"
          placeholder="What do you do?"
          maxLength={PROFESSION_MAX_LENGTH}
          value={customText}
          onValueChange={(text: string) =>
            onSelectProfession(text.trim() ? text : OTHER_PROFESSION)
          }
          onSubmit={() => {
            if (draftChoice) onContinue();
          }}
        />
      )}
      <OnboardingCTAButton disabled={!draftChoice} onClick={onContinue}>
        Continue
      </OnboardingCTAButton>
    </div>
  );
}

function HeardFromInput({
  draftChoice,
  onSelect,
  onContinue,
}: HeardFromModeProps) {
  return (
    <div className={REPLY_WRAPPER_CLASS}>
      <OptionChips
        label="Where did you hear about GAIA?"
        options={heardFromOptions}
        isSelected={(value) => value === draftChoice}
        onSelect={onSelect}
      />
      <OnboardingCTAButton disabled={!draftChoice} onClick={onContinue}>
        Continue
      </OnboardingCTAButton>
    </div>
  );
}

function NeedsInput({
  profession,
  selectedNeeds,
  otherNeed,
  otherOpen,
  atCap,
  canContinue,
  onToggleNeed,
  onToggleOtherNeed,
  onOtherNeedChange,
  onContinue,
}: NeedsModeProps) {
  const selected = new Set<string>(selectedNeeds);
  const picksLeft = NEEDS_MAX_SELECTION - selected.size - (otherOpen ? 1 : 0);
  const rolePhrase = profession ? ROLE_PHRASES[profession] : undefined;
  const personalisedNote = (value: string) =>
    rolePhrase && isRoleNeed(value)
      ? `Personalised for you, since you're ${rolePhrase}`
      : null;

  const handleSelect = (value: string) => {
    if (value === OTHER_NEED) onToggleOtherNeed();
    else onToggleNeed(value);
  };

  return (
    <div className={REPLY_WRAPPER_CLASS}>
      <OptionChips
        label="What do you want off your plate first?"
        options={[...needOptionsFor(profession), OTHER_NEED_OPTION]}
        isSelected={(value) =>
          value === OTHER_NEED ? otherOpen : selected.has(value)
        }
        isDisabled={() => atCap}
        personalisedNote={personalisedNote}
        onSelect={handleSelect}
      />
      <p
        className={`w-full text-right text-xs ${picksLeft > 0 ? "text-zinc-300" : "text-zinc-500"}`}
      >
        {needsHint(picksLeft)}
      </p>
      {otherOpen && (
        <OwnWordsInput
          label="Something else, in your words"
          placeholder="What else should I take over?"
          maxLength={OTHER_NEED_MAX_LENGTH}
          value={otherNeed}
          onValueChange={onOtherNeedChange}
          onSubmit={() => {
            if (canContinue) onContinue();
          }}
        />
      )}
      <OnboardingCTAButton disabled={!canContinue} onClick={onContinue}>
        Continue
      </OnboardingCTAButton>
    </div>
  );
}

interface OwnWordsInputProps {
  label: string;
  placeholder: string;
  maxLength: number;
  value: string;
  onValueChange: (value: string) => void;
  onSubmit: () => void;
}

/** How close to the cap the text has to get before we start counting out loud.
 * Showing "0/50" from the first keystroke turns a free-text answer into a form
 * field; showing nothing at all is why the cap felt like a broken keyboard. */
const COUNTER_REVEAL_WINDOW = 10;

/** The small free-text field a catch-all chip opens. Enter submits the turn. */
function OwnWordsInput({
  label,
  placeholder,
  maxLength,
  value,
  onValueChange,
  onSubmit,
}: OwnWordsInputProps) {
  // `maxLength` stops the keystroke silently, so the only way a user learns
  // the cap exists is if we say so — quietly near the end, plainly at it.
  const remaining = maxLength - value.length;
  const isAtLimit = remaining <= 0;
  const showsCounter = remaining <= COUNTER_REVEAL_WINDOW;

  return (
    <TextField
      aria-label={label}
      isInvalid={isAtLimit}
      // The counter and message sit under the field, so the row can grow taller
      // but never wider — `max-w-56` above stays the field's whole width.
      className={inputVariants({ size: "sm", className: "max-w-56" })}
    >
      <Input
        placeholder={placeholder}
        maxLength={maxLength}
        value={value}
        onChange={(event) => onValueChange(event.target.value)}
        onKeyDown={(event) => {
          // Enter also confirms a candidate in CJK input methods; submitting
          // then would send half a word.
          if (event.nativeEvent.isComposing) return;
          if (event.key === "Enter") onSubmit();
        }}
        variant="secondary"
        autoFocus
      />
      {showsCounter && !isAtLimit && (
        <Description className="text-xs">
          {`${value.length}/${maxLength}`}
        </Description>
      )}
      {isAtLimit && (
        <FieldError className="text-xs">
          {`Keep it under ${maxLength} characters`}
        </FieldError>
      )}
    </TextField>
  );
}
