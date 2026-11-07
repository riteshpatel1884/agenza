import ChatInput from "./ChatInput";
import { AlertIcon } from "./icons";
import { formatCountdown } from "../lib/chatUtils";

/** Error / usage-lock banner above the message composer. */
export default function ChatFooter({ errorMsg, chatLocked, secondsLeft, onSend, disabled, getToken }) {
  return (
    <div className="relative z-10">
      {(errorMsg || chatLocked) && (
        <div className="mx-auto flex w-full max-w-2xl items-center gap-2 px-4 pb-2 text-[13px] text-[var(--danger)]">
          <AlertIcon />
          {chatLocked
            ? `You've reached your hourly usage limit. Chat unlocks again in ${formatCountdown(secondsLeft)}.`
            : errorMsg}
        </div>
      )}

      {/* getToken enables the composer's resume attach button (it hides without it). */}
      <ChatInput onSend={onSend} disabled={disabled} getToken={getToken} />
    </div>
  );
}