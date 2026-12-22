import {
  Button,
  Host,
  Image,
  Menu,
  RNHostView,
  Section,
  Text,
} from "@expo/ui/swift-ui";
import { accessibilityLabel, menuOrder } from "@expo/ui/swift-ui/modifiers";
import type { SystemMenuProps } from "./SystemMenu.types";

/** The system's own glass menu. */
export function SystemMenu({
  accessibilityLabel: label,
  trigger,
  header,
  sections,
}: SystemMenuProps) {
  return (
    <Host matchContents colorScheme="dark">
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
        {sections.map(({ id, items }) => (
          <Section key={id}>
            {items.map((item) => (
              <Button
                key={item.label}
                role={item.isDanger ? "destructive" : "default"}
                onPress={item.onPress}
              >
                <Image assetName={item.icon} />
                <Text>{item.label}</Text>
              </Button>
            ))}
          </Section>
        ))}
      </Menu>
    </Host>
  );
}
