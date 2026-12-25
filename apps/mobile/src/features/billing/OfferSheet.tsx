import type { ReactNode } from "react";
import { ScrollView, View } from "react-native";
import { Cancel01Icon } from "@/components/icons";
import { EdgeFade } from "@/ui/EdgeFade";
import {
  FloatingFooter,
  FooterSpacer,
  HIDING_FADE,
  useFooterSpace,
} from "@/ui/FloatingFooter";
import { GlassIconButton } from "@/ui/GlassIconButton";
import { themedStyles } from "@/ui/theme";

/** Room for the close button, which the sheet's own drag handle sits above. */
const TOP_SPACE = 76;
const GUTTER = 20;
/** Past this the largest text sizes break the title inside a word. */
export const TITLE_GROWTH = 1.6;

interface OfferSheetProps {
  onClose: () => void;
  /** What floats over the end: the one thing to do here. */
  footer?: ReactNode;
  /** A short answer sits in the middle; a long page starts at the top. */
  isCentered?: boolean;
  testID: string;
  children: ReactNode;
}

/** One scroll that fades out under a close button and whatever floats at its end. */
export function OfferSheet({
  onClose,
  footer,
  isCentered = false,
  testID,
  children,
}: OfferSheetProps) {
  const styles = useStyles();
  const space = useFooterSpace();
  return (
    <View style={styles.root} testID={testID}>
      <ScrollView
        contentContainerStyle={[
          styles.content,
          isCentered && styles.centered,
          footer && isCentered ? styles.evened : null,
        ]}
        showsVerticalScrollIndicator={false}
      >
        {children}
        <FooterSpacer {...space} />
        {footer ? <View style={styles.clearOfFade} /> : null}
      </ScrollView>
      <EdgeFade edge="top" height={TOP_SPACE} />
      <View style={styles.close}>
        <GlassIconButton
          icon={Cancel01Icon}
          accessibilityLabel="Close"
          onPress={onClose}
          testID="plans-close"
        />
      </View>
      <FloatingFooter space={space} hidesUnder>
        {footer}
      </FloatingFooter>
    </View>
  );
}

const useStyles = themedStyles((colors) => ({
  root: { flex: 1, backgroundColor: colors.bg },
  content: { flexGrow: 1, paddingTop: TOP_SPACE, paddingHorizontal: GUTTER },
  clearOfFade: { height: HIDING_FADE },
  /** As much above as the fade takes below, so a short answer keeps its middle. */
  evened: { paddingTop: TOP_SPACE + HIDING_FADE },
  centered: { justifyContent: "center" },
  close: { position: "absolute", top: 16, right: 16 },
}));
