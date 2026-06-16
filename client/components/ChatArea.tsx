import { ChatUiMessage } from '@/lib/types';
import { ChatMessage } from './ChatMessage';
import { ChatInput } from './ChatInput';

interface ChatAreaProps {
  messages: ChatUiMessage[];
  onSend: (text: string) => void;
  onRetry: (assistantId: string, text: string) => void;
  isSending: boolean;
}

export function ChatArea({ messages, onSend, onRetry, isSending }: ChatAreaProps) {
  return (
    <section className="flex-1 flex flex-col bg-white border-r border-slate-500/20">
      <div className="flex-1 overflow-y-auto p-8 space-y-8">
        {messages.map((message) => (
          <ChatMessage key={message.id} message={message} onRetry={onRetry} />
        ))}
      </div>
      <ChatInput onSend={onSend} isSending={isSending} />
    </section>
  );
}
