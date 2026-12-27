import ReactMarkdown from "react-markdown";
import type { UiMessage } from "../types";
import { SourceList } from "./SourceList";

interface Props {
  message: UiMessage;
  onOpenSource: (documentId: number, chunkIndex: number) => void;
}

export function MessageBubble({ message, onOpenSource }: Props) {
  const isUser = message.role === "user";
  return (
    <div className={`message ${message.role}`}>
      <div className="avatar" aria-hidden="true">
        {isUser ? "You" : "AI"}
      </div>
      <div className="message-body">
        {isUser ? (
          <p className="user-text">{message.content}</p>
        ) : (
          <>
            <div className="markdown">
              <ReactMarkdown>{message.content}</ReactMarkdown>
              {message.status === "streaming" && <span className="cursor" />}
            </div>
            {message.status === "error" && (
              <div className="banner error" role="alert">
                {message.error ?? "Something went wrong."}
              </div>
            )}
            {!!message.droppedMessages && (
              <p className="notice">
                This chat is longer than the model's context window: the oldest{" "}
                {message.droppedMessages} message{message.droppedMessages === 1 ? " was" : "s were"}{" "}
                left out.
              </p>
            )}
            {!!message.invalidCitations?.length && (
              <p className="notice">
                The answer cites {message.invalidCitations.map((n) => `[${n}]`).join(", ")}, but no
                such source exists. Check the answer against the sources below.
              </p>
            )}
            <SourceList sources={message.sources} onOpen={onOpenSource} />
          </>
        )}
      </div>
    </div>
  );
}
