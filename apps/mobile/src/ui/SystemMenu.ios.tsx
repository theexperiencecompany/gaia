import {
  Button,
  ControlGroup,
  Host,
  Image,
  Menu,
  RNHostView,
  Section,
  Text,
} from "@expo/ui/swift-ui";
import { accessibilityLabel, menuOrder } from "@expo/ui/swift-ui/modifiers";
import { useThemeName } from "@/ui/theme";
import type { SystemMenuItem, SystemMenuProps } from "./SystemMenu.types";

const menuButton = ({ label, icon, isDanger, onPress }: SystemMenuItem) => (
  <Button
    key={label}
    role={isDanger ? "destructive" : "default"}
    onPress={onPress}
  >
    <Image assetName={icon} />
    <Text>{label}</Text>
  </Button>
);

/** The system's own glass menu. */
export function SystemMenu({
  accessibilityLabel: label,
  trigger,
  header,
  sections,
}: SystemMenuProps) {
  const theme = useThemeName();
  return (
    // SwiftUI moves its content out from under the keyboard, and its trigger already moves with its row.
    <Host matchContents colorScheme={theme} ignoreSafeArea="keyboard">
      <Menu
        // Opening upwards, iOS would otherwise reverse the items.
        modifiers={[menuOrder("fixed"), accessibilityLabel(label)]}
        label={<RNHostView matchContents>{trigger}</RNHostView>}
      >
        {header ? (
          <Section>
            <Button onPress={header.onPress}>
              <Text>{header.title}</Text>
              <Text>{header.subtitle ?? ""}</Text>
            </Button>
          </Section>
        ) : null}
        {sections.map(({ id, items, isRow }) => (
          <Section key={id}>
            {isRow ? (
              <ControlGroup>{items.map(menuButton)}</ControlGroup>
            ) : (
              items.map(menuButton)
            )}
          </Section>
        ))}
      </Menu>
    </Host>
  );
}
