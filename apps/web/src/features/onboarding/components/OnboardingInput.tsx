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

import {
  Chip,
  Description,
  FieldError,
  Input,
  TextField,
  Tooltip,
} from "@heroui/react";
import { SparklesIcon } from "@icons";
import { OPTION_STYLE } from "@shared/cards/option-style";
import type { OptionValue } from "@shared/onboarding/options.types";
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
} from "@shared/onboarding/questions";
import * as m from "motion/react-m";
import { memo } from "react";
import { Press } from "@/components/card-kit/press";
import { inputVariants } from "@/components/shared/controlVariants";
import { shapeVariants } from "@/components/shared/shape";
import { EASE_OUT_QUART } from "../constants/motion";
import { OnboardingCTAButton } from "./OnboardingCTAButton";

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
}: Readonly<ProfessionModeProps>) {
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
      <OnboardingCTAButton isDisabled={!draftChoice} onPress={onContinue}>
        Continue
      </OnboardingCTAButton>
    </div>
  );
}

function HeardFromInput({
  draftChoice,
  onSelect,
  onContinue,
}: Readonly<HeardFromModeProps>) {
  return (
    <div className={REPLY_WRAPPER_CLASS}>
      <OptionChips
        label="Where did you hear about GAIA?"
        options={heardFromOptions}
        isSelected={(value) => value === draftChoice}
        onSelect={onSelect}
      />
      <OnboardingCTAButton isDisabled={!draftChoice} onPress={onContinue}>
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
}: Readonly<NeedsModeProps>) {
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
        className={`w-full text-right text-xs ${picksLeft > 0 ? "text-ink-body" : "text-ink-faint"}`}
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
      <OnboardingCTAButton isDisabled={!canContinue} onPress={onContinue}>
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
}: Readonly<OwnWordsInputProps>) {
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

interface OptionChipsProps {
  label: string;
  options: readonly { value: OptionValue; label: string }[];
  isSelected: (value: string) => boolean;
  /** Chips that can no longer be picked (the Q2 cap); selected ones stay live. */
  isDisabled?: (value: string) => boolean;
  /** Tooltip for chips picked for this person; the chip gets a sparkle. */
  personalisedNote?: (value: string) => string | null;
  onSelect: (value: string) => void;
}

const CHIP_STAGGER_SECONDS = 0.035;

function OptionChips({
  label,
  options,
  isSelected,
  isDisabled,
  personalisedNote,
  onSelect,
}: Readonly<OptionChipsProps>) {
  return (
    // <fieldset> is the semantic grouping element; `min-w-0` defeats its UA
    // `min-inline-size: min-content`, which would otherwise stop the pills wrapping.
    <fieldset
      aria-label={label}
      className="flex w-full min-w-0 flex-wrap justify-end gap-2.5"
    >
      {options.map((option, index) => {
        const selected = isSelected(option.value);
        const disabled = !selected && (isDisabled?.(option.value) ?? false);
        const note = personalisedNote?.(option.value) ?? null;
        const { icon: Icon, tint } = OPTION_STYLE[option.value];
        const chip = (
          <Chip<"button">
            size="lg"
            variant="tertiary"
            aria-pressed={selected}
            aria-disabled={disabled}
            render={(props) => <Press {...props} />}
            onClick={() => {
              if (!disabled) onSelect(option.value);
            }}
            // One pastel per option, on the fill, the text and the icon; the
            // fill goes solid when picked. Founder's call, not a theme override.
            className={shapeVariants({
              shape: "pill",
              className: `cursor-pointer ${selected ? tint.active : tint.idle} ${disabled ? "pointer-events-none opacity-50" : ""}`,
            })}
          >
            <Icon className="size-4 shrink-0" />
            <Chip.Label className="font-medium">{option.label}</Chip.Label>
            {note ? <SparklesIcon className="size-3.5 shrink-0" /> : null}
          </Chip>
        );
        return (
          // Chips arrive one after another, like a reply being typed out, and
          // give a little under the finger when pressed.
          <m.div
            key={option.value}
            initial={{ opacity: 0, y: 6, scale: 0.96 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            whileTap={{ scale: 0.95 }}
            transition={{
              delay: index * CHIP_STAGGER_SECONDS,
              duration: 0.3,
              ease: EASE_OUT_QUART,
            }}
          >
            {/* A picked chip lifts a touch, the same for every chip: the
                tooltip wrapper on the personalised ones must not be the only
                thing that makes a selection feel like one. */}
            <m.span
              className="relative inline-block"
              style={{ zIndex: selected ? 1 : 0 }}
              animate={{ scale: selected ? 1.04 : 1 }}
              transition={{ type: "spring", stiffness: 500, damping: 28 }}
            >
              {note ? (
                <Tooltip delay={200}>
                  <Tooltip.Trigger>{chip}</Tooltip.Trigger>
                  <Tooltip.Content placement="top">{note}</Tooltip.Content>
                </Tooltip>
              ) : (
                chip
              )}
            </m.span>
          </m.div>
        );
      })}
    </fieldset>
  );
}
