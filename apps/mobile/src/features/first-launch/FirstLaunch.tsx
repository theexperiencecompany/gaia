import { useReducedMotion } from "react-native-reanimated";
import { Boundary } from "./components/Boundary";
import { type LaunchProps, LivingLaunch } from "./components/LivingLaunch";
import { PlainLaunch } from "./components/PlainLaunch";

/** What someone signed out sees: the whole opening the first time ever on this phone, and its end after that. */
export function FirstLaunch(props: LaunchProps) {
  const prefersCalm = useReducedMotion();
  return (
    <Boundary fallback={<PlainLaunch>{props.children}</PlainLaunch>}>
      <LivingLaunch
        {...props}
        isCalm={prefersCalm || props.rehearsal?.isStill === true}
      />
    </Boundary>
  );
}
