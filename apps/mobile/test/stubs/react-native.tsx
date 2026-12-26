/** React Native drawn with DOM elements: enough to see which parts are on screen, and never where. */
import {
  createElement,
  type ReactNode,
  type Ref,
  useEffect,
  useEffectEvent,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { keyboard } from "./keyboard";

type Styles = Record<string, unknown>;

interface TouchEvent {
  nativeEvent: Record<"pageX" | "pageY" | "locationX" | "locationY", number>;
}

/** A DOM press as a touch; every view starts at the corner of the screen here. */
const touchAt = ({
  clientX = 0,
  clientY = 0,
}: {
  clientX?: number;
  clientY?: number;
}): TouchEvent => ({
  nativeEvent: {
    pageX: clientX,
    pageY: clientY,
    locationX: clientX,
    locationY: clientY,
  },
});

interface HostProps {
  testID?: string;
  accessibilityLabel?: string;
  accessibilityElementsHidden?: boolean;
  importantForAccessibility?: string;
  pointerEvents?: string;
  collapsable?: boolean;
  disabled?: boolean;
  onTouchStart?: (event: unknown) => void;
  onPress?: (event: TouchEvent) => void;
  onLayout?: (event: unknown) => void;
  placeholder?: string;
  value?: string;
  onChangeText?: (text: string) => void;
  children?: ReactNode;
  ref?: Ref<HTMLElement>;
}

/**
 * Whether the native view holds its children itself (ViewShadowNode::initialize). When this
 * changes, React Native moves them to another parent, and an input that is moved loses the keyboard.
 */
const holdsChildren = ({
  collapsable,
  pointerEvents,
  accessibilityElementsHidden,
  importantForAccessibility = "auto",
}: HostProps) =>
  collapsable === false ||
  pointerEvents === "none" ||
  pointerEvents === "box-only" ||
  accessibilityElementsHidden === true ||
  importantForAccessibility !== "auto";

const LAYOUT = { x: 0, y: 0, width: 390, height: 100 };

function Host({ tag, ...props }: HostProps & { tag: string }) {
  const { disabled, onPress, onTouchStart, onLayout, onChangeText, children } =
    props;
  const holds = holdsChildren(props);
  const held = useRef(holds);
  useLayoutEffect(() => {
    if (held.current !== holds) keyboard.dismiss();
    held.current = holds;
  }, [holds]);
  // iOS measures the hint when the input is laid out, and a new hint asks for no new layout: one
  // that was empty then keeps no height (RCTUITextView layoutSubviews and _updatePlaceholder).
  const [hasRoomForHint] = useState(!!props.placeholder);
  const layOut = useEffectEvent(() =>
    onLayout?.({ nativeEvent: { layout: LAYOUT } }),
  );
  useEffect(() => {
    layOut();
  }, []);
  return createElement(
    tag,
    {
      ref: props.ref,
      "data-testid": props.testID,
      "aria-label": props.accessibilityLabel,
      "aria-hidden": props.accessibilityElementsHidden,
      // A touch belongs to the innermost thing that takes it.
      onClick: onPress
        ? (event: MouseEvent) => {
            event.stopPropagation();
            if (!disabled) onPress(touchAt(event));
          }
        : undefined,
      // A finger going down is felt by everything it is in.
      onPointerDown: onTouchStart
        ? (event: MouseEvent) =>
            onTouchStart({
              ...touchAt(event),
              stopPropagation: () => event.stopPropagation(),
            })
        : undefined,
      ...(tag === "textarea" && {
        value: props.value,
        placeholder: hasRoomForHint ? props.placeholder : undefined,
        onFocus: keyboard.ask,
        onChange: (event: { target: { value: string } }) =>
          onChangeText?.(event.target.value),
      }),
    },
    children,
  );
}

export const View = (props: HostProps) => <Host tag="div" {...props} />;
export const ScrollView = (props: HostProps) => <Host tag="div" {...props} />;
export const Pressable = (props: HostProps) => <Host tag="div" {...props} />;
export const Switch = ({
  value,
  onValueChange,
  ...props
}: Omit<HostProps, "value"> & {
  value: boolean;
  onValueChange: (value: boolean) => void;
}) => <Host tag="div" {...props} onPress={() => onValueChange(!value)} />;
export const Text = (props: HostProps) => <Host tag="span" {...props} />;
export const ActivityIndicator = () => <progress />;
export const TextInput = (props: HostProps) => (
  <Host tag="textarea" {...props} />
);
export const Keyboard = keyboard;
export const Platform = { OS: "ios", Version: "26.0" };
export const Modal = ({
  visible,
  children,
}: {
  visible: boolean;
  children: ReactNode;
}) => (visible ? children : null);
export const BackHandler = {
  addEventListener: () => ({ remove: () => undefined }),
};
interface AlertButton {
  text: string;
  onPress?: () => void;
}
/** Asks nothing by itself; a test answers by spying on it. */
export const Alert = {
  alert: (_title: string, _message?: string, _buttons?: AlertButton[]) =>
    undefined,
};
export const Share = { share: async () => ({ action: "sharedAction" }) };
export const PixelRatio = { getFontScale: () => 1 };
const appListeners = new Set<(state: string) => void>();
export const AppState = {
  addEventListener: (_event: string, listener: (state: string) => void) => {
    appListeners.add(listener);
    return { remove: () => appListeners.delete(listener) };
  },
};
/** The person leaves the app, or comes back to it. */
export const sendAppTo = (state: "active" | "background") => {
  for (const tell of appListeners) tell(state);
};
export const AccessibilityInfo = {
  announceForAccessibility: () => undefined,
  isReduceTransparencyEnabled: async () => false,
  addEventListener: () => ({ remove: () => undefined }),
};
export const useWindowDimensions = () => ({ width: 390, height: 844 });
export const StyleSheet = {
  create: (styles: Styles) => styles,
  flatten: (style: unknown): Styles =>
    Object.assign({}, ...[style].flat(Number.POSITIVE_INFINITY)),
  absoluteFill: {},
  hairlineWidth: 1,
};
