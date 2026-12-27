import { GaiaSlot } from "./GaiaSlot";
import { useStatusBubble } from "./growing";
import { WorkingLine } from "./WorkingLine";

/** What GAIA does now, said in the bubble that becomes its answer. */
export function WorkingRow({ text }: Readonly<{ text: string }>) {
  const bubble = useStatusBubble();
  return (
    <div
      data-testid="chat-loading-row"
      aria-live="polite"
      className="mt-2 flex items-end gap-3 first:mt-0"
    >
      <GaiaSlot name="work" />
      <div
        ref={bubble}
        className="imessage-bubble imessage-from-them imessage-grouped-last min-w-0"
      >
        <WorkingLine text={text} />
      </div>
    </div>
  );
}
