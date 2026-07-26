'use client';

import { useCallback, useEffect, useState } from 'react';

import { Header } from '@/components/HeaderChatBot';
import SideBar from '@/components/SideBar';
import { ChatArea } from '@/components/ChatArea';
import { InsightsPanel } from '@/components/InsightsPanel';
import { AuthUser, getCurrentUser } from '@/lib/auth-api';
import {
  askChatbot,
  getThread,
  listThreads,
  ThreadListItem,
  ThreadMessage,
} from '@/lib/chat-api';
import { ChatUiMessage } from '@/lib/types';

let messageCounter = 0;
function nextId(prefix: string): string {
  messageCounter += 1;
  return `${prefix}-${messageCounter}`;
}

// Map a persisted thread message to the shape the chat UI renders.
function toUiMessage(msg: ThreadMessage): ChatUiMessage {
  return {
    id: msg.id,
    role: msg.role === 'assistant' ? 'ai' : 'user',
    content: msg.content,
    citations: msg.citations.map((c) => ({
      citation_no: c.citation_no,
      document_id: c.document_id ?? '',
      chunk_id: c.chunk_id ?? '',
      page_number: c.page_number ?? 0,
      source_title: c.source_title ?? null,
      snippet: c.snippet ?? null,
    })),
  };
}

export default function ChatbotPage() {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [messages, setMessages] = useState<ChatUiMessage[]>([]);
  const [threadId, setThreadId] = useState<string | null>(null);
  const [isSending, setIsSending] = useState(false);
  const [threads, setThreads] = useState<ThreadListItem[]>([]);
  const [isLoadingThreads, setIsLoadingThreads] = useState(false);
  const [isLoadingThread, setIsLoadingThread] = useState(false);

  const refreshThreads = useCallback(async () => {
    setIsLoadingThreads(true);
    try {
      const data = await listThreads();
      setThreads(data.threads);
    } catch {
      // 401s handled by the route guard; ignore transient list failures.
    } finally {
      setIsLoadingThreads(false);
    }
  }, []);

  useEffect(() => {
    let mounted = true;
    getCurrentUser()
      .then((u) => {
        if (mounted) setUser(u);
      })
      .catch(() => {
        // 401s are handled by the route guard; ignore here.
      });
    void refreshThreads();
    return () => {
      mounted = false;
    };
  }, [refreshThreads]);

  const handleNewChat = useCallback(() => {
    if (isSending) return;
    setMessages([]);
    setThreadId(null);
  }, [isSending]);

  const handleSelectThread = useCallback(
    async (id: string) => {
      if (isSending || id === threadId) return;
      setIsLoadingThread(true);
      setThreadId(id);
      try {
        const detail = await getThread(id);
        setMessages(detail.messages.map(toUiMessage));
      } catch {
        setMessages([]);
      } finally {
        setIsLoadingThread(false);
      }
    },
    [isSending, threadId],
  );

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
            onPhase: (phase) => {
              patchAssistant({ streamPhase: phase });
            },
            onMetadata: ({ thread_id, citations }) => {
              if (thread_id) {
                setThreadId(thread_id);
              }
              patchAssistant({ citations });
            },
            onToken: (delta) => {
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === assistantId
                    ? { ...m, content: m.content + delta, streamPhase: null }
                    : m,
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
          streamPhase: null,
          error: result.status === 'error',
          errorCode: result.error?.code ?? null,
          retryText: text,
        });

        // Refresh sidebar so a new thread appears and existing ones re-sort.
        void refreshThreads();
      } catch {
        patchAssistant({
          content: '',
          status: 'error',
          isStreaming: false,
          error: true,
          errorCode: 'NETWORK_INTERRUPTED',
          retryText: text,
        });
      } finally {
        setIsSending(false);
      }
    },
    [threadId, refreshThreads],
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
        streamPhase: 'contextualize',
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
            ? {
                ...m,
                content: '',
                status: undefined,
                error: false,
                isStreaming: true,
                streamPhase: 'contextualize',
              }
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
        <SideBar
          user={user}
          onNewChat={handleNewChat}
          threads={threads}
          activeThreadId={threadId}
          isLoadingThreads={isLoadingThreads}
          onSelectThread={handleSelectThread}
        />
        <ChatArea messages={messages} onSend={handleSend} onRetry={handleRetry} isSending={isSending || isLoadingThread} />
        <InsightsPanel citations={latestCitations} />
      </main>
    </div>
  );
}
