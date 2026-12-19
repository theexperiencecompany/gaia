import type React from "react";
import { createContext, useContext } from "react";
import {
  Pressable,
  Text as RNText,
  type StyleProp,
  View,
  type ViewStyle,
} from "react-native";
import { cn } from "@/lib/utils";

type ButtonVariant =
  | "primary"
  | "secondary"
  | "tertiary"
  | "danger"
  | "ghost"
  | "default-soft";

const ButtonTextTone = createContext("text-zinc-100");

const BUTTON_BG: Record<ButtonVariant, string> = {
  primary: "bg-[#00bbff]",
  secondary: "bg-zinc-800",
  tertiary: "bg-zinc-900",
  danger: "bg-red-500",
  ghost: "bg-transparent",
  "default-soft": "bg-zinc-800",
};

const BUTTON_TEXT: Record<ButtonVariant, string> = {
  primary: "text-black",
  secondary: "text-zinc-100",
  tertiary: "text-zinc-200",
  danger: "text-white",
  ghost: "text-zinc-300",
  "default-soft": "text-zinc-100",
};

function ButtonLabel({
  children,
  className,
}: {
  children?: React.ReactNode;
  className?: string;
}) {
  const tone = useContext(ButtonTextTone);
  return (
    <RNText className={cn("text-sm font-semibold", tone, className)}>
      {children}
    </RNText>
  );
}

interface ButtonProps {
  variant?: ButtonVariant;
  size?: "sm" | "md";
  isDisabled?: boolean;
  isIconOnly?: boolean;
  onPress?: () => void;
  className?: string;
  children?: React.ReactNode;
}

function Button({
  variant = "secondary",
  size = "md",
  isDisabled = false,
  isIconOnly = false,
  onPress,
  className,
  children,
}: ButtonProps) {
  return (
    <ButtonTextTone.Provider value={BUTTON_TEXT[variant]}>
      <Pressable
        disabled={isDisabled}
        onPress={onPress}
        style={({ pressed }) => (pressed ? { opacity: 0.72 } : undefined)}
        className={cn(
          "flex-row items-center justify-center rounded-lg",
          isIconOnly
            ? "h-8 w-8 p-0"
            : size === "sm"
              ? "px-3 py-1.5"
              : "px-4 py-2",
          BUTTON_BG[variant],
          isDisabled && "opacity-40",
          className,
        )}
      >
        {children}
      </Pressable>
    </ButtonTextTone.Provider>
  );
}
Button.Label = ButtonLabel;

type ChipColor =
  | "default"
  | "success"
  | "danger"
  | "warning"
  | "info"
  | "accent"
  | "primary";

const ChipTextTone = createContext("text-zinc-300");

const CHIP_BG: Record<ChipColor, string> = {
  default: "bg-zinc-800",
  success: "bg-emerald-500/15",
  danger: "bg-red-500/15",
  warning: "bg-amber-500/15",
  info: "bg-sky-500/15",
  accent: "bg-sky-500/15",
  primary: "bg-sky-500/15",
};

const CHIP_TEXT: Record<ChipColor, string> = {
  default: "text-zinc-300",
  success: "text-emerald-400",
  danger: "text-red-400",
  warning: "text-amber-400",
  info: "text-sky-400",
  accent: "text-sky-400",
  primary: "text-sky-400",
};

function ChipLabel({
  children,
  className,
}: {
  children?: React.ReactNode;
  className?: string;
}) {
  const tone = useContext(ChipTextTone);
  return (
    <RNText className={cn("text-xs font-medium", tone, className)}>
      {children}
    </RNText>
  );
}

interface ChipProps {
  size?: "sm" | "md";
  variant?: string;
  color?: ChipColor;
  animation?: string;
  onPress?: () => void;
  className?: string;
  children?: React.ReactNode;
}

function Chip({
  size = "sm",
  color = "default",
  onPress,
  className,
  children,
}: ChipProps) {
  const body = (
    <View
      className={cn(
        "flex-row items-center rounded-full",
        size === "sm" ? "px-2 py-0.5" : "px-2.5 py-1",
        CHIP_BG[color] ?? CHIP_BG.default,
        className,
      )}
    >
      {children}
    </View>
  );
  return (
    <ChipTextTone.Provider value={CHIP_TEXT[color] ?? CHIP_TEXT.default}>
      {onPress ? <Pressable onPress={onPress}>{body}</Pressable> : body}
    </ChipTextTone.Provider>
  );
}
Chip.Label = ChipLabel;

function Card({
  className,
  style,
  children,
}: {
  variant?: string;
  className?: string;
  style?: StyleProp<ViewStyle>;
  children?: React.ReactNode;
}) {
  return (
    <View style={style} className={cn("rounded-2xl bg-zinc-900/80", className)}>
      {children}
    </View>
  );
}

function CardBody({
  className,
  style,
  children,
}: {
  className?: string;
  style?: StyleProp<ViewStyle>;
  children?: React.ReactNode;
}) {
  return (
    <View style={style} className={className}>
      {children}
    </View>
  );
}

function CardHeader({
  className,
  style,
  children,
}: {
  className?: string;
  style?: StyleProp<ViewStyle>;
  children?: React.ReactNode;
}) {
  return (
    <View style={style} className={className}>
      {children}
    </View>
  );
}

Card.Body = CardBody;
Card.Header = CardHeader;

function PressableFeedback({
  onPress,
  className,
  style,
  children,
}: {
  onPress?: () => void;
  className?: string;
  style?: StyleProp<ViewStyle>;
  children?: React.ReactNode;
}) {
  return (
    <Pressable
      onPress={onPress}
      className={className}
      style={({ pressed }) => [style, pressed ? { opacity: 0.85 } : undefined]}
    >
      {children}
    </Pressable>
  );
}

export { Button, Card, Chip, PressableFeedback };
