'use client';

import { useCallback, useEffect, useState } from 'react';

import { Header } from '@/components/HeaderChatBot';
import SideBar from '@/components/SideBar';
import { ChatArea } from '@/components/ChatArea';
import { InsightsPanel } from '@/components/InsightsPanel';
import { AuthUser, getCurrentUser } from '@/lib/auth-api';
import { askChatbot } from '@/lib/chat-api';
import { ChatUiMessage } from '@/lib/types';

let messageCounter = 0;
function nextId(prefix: string): string {
  messageCounter += 1;
  return `${prefix}-${messageCounter}`;
}

export default function ChatbotPage() {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [messages, setMessages] = useState<ChatUiMessage[]>([]);
  const [threadId, setThreadId] = useState<string | null>(null);
  const [isSending, setIsSending] = useState(false);

  useEffect(() => {
    let mounted = true;
    getCurrentUser()
      .then((u) => {
        if (mounted) setUser(u);
      })
      .catch(() => {
        // 401s are handled by the route guard; ignore here.
      });
    return () => {
      mounted = false;
    };
  }, []);

  const handleNewChat = useCallback(() => {
    if (isSending) return;
    setMessages([]);
    setThreadId(null);
  }, [isSending]);

  const runAsk = useCallback(
    async (text: string, assistantId: string) => {
      setIsSending(true);

      const patchAssistant = (patch: Partial<ChatUiMessage>) => {
        setMessages((prev) =>
          prev.map((m) => (m.id === assistantId ? { ...m, ...patch } : m)),
        );
      };

      try {
        const result = await askChatbot(
          text,
          { threadId: threadId ?? undefined, stream: true },
          {
            onToken: (delta) => {
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === assistantId ? { ...m, content: m.content + delta } : m,
                ),
              );
            },
          },
        );

        if (result.thread_id) {
          setThreadId(result.thread_id);
        }

        const displayContent =
          result.status === 'clarify'
            ? result.clarification_prompt ?? ''
            : result.answer ?? '';

        patchAssistant({
          content: displayContent,
          status: result.status,
          abstainReason: result.abstain_reason,
          citations: result.citations,
          isStreaming: false,
          error: result.status === 'error',
          retryText: text,
        });
      } catch {
        patchAssistant({
          content: '',
          status: 'error',
          isStreaming: false,
          error: true,
          retryText: text,
        });
      } finally {
        setIsSending(false);
      }
    },
    [threadId],
  );

  const handleSend = useCallback(
    (text: string) => {
      if (isSending) return;

      const userMsg: ChatUiMessage = { id: nextId('u'), role: 'user', content: text };
      const assistantId = nextId('a');
      const assistantMsg: ChatUiMessage = {
        id: assistantId,
        role: 'ai',
        content: '',
        isStreaming: true,
      };
      setMessages((prev) => [...prev, userMsg, assistantMsg]);
      void runAsk(text, assistantId);
    },
    [isSending, runAsk],
  );

  const handleRetry = useCallback(
    (assistantId: string, text: string) => {
      if (isSending) return;
      setMessages((prev) =>
        prev.map((m) =>
          m.id === assistantId
            ? { ...m, content: '', status: undefined, error: false, isStreaming: true }
            : m,
        ),
      );
      void runAsk(text, assistantId);
    },
    [isSending, runAsk],
  );

  const latestCitations =
    [...messages].reverse().find((m) => m.role === 'ai' && (m.citations?.length ?? 0) > 0)?.citations ?? [];

  return (
    <div className="bg-white font-sans text-slate-900 h-screen flex flex-col overflow-hidden">
      <Header />
      <main className="flex flex-1 overflow-hidden">
        <SideBar user={user} onNewChat={handleNewChat} />
        <ChatArea messages={messages} onSend={handleSend} onRetry={handleRetry} isSending={isSending} />
        <InsightsPanel citations={latestCitations} />
      </main>
    </div>
  );
}
