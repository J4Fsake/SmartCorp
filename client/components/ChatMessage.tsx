import { ChatUiMessage } from '@/lib/types';
import {
  abstainNotice,
  resolveChatLocale,
  streamErrorNotice,
  streamPhaseNotice,
} from '@/lib/chat-i18n';
import { Sparkles, Copy, ThumbsUp, ThumbsDown, AlertTriangle, HelpCircle, RotateCw, Info } from 'lucide-react';

interface ChatMessageProps {
  message: ChatUiMessage;
  onRetry: (assistantId: string, text: string) => void;
}

export function ChatMessage({ message, onRetry }: ChatMessageProps) {
  if (message.role === 'user') {
    return (
      <div className="flex justify-end items-start gap-4">
        <div className="max-w-[80%] bg-slate-100 text-slate-900 p-4 rounded-xl rounded-tr-none border border-slate-200 shadow-sm">
          <p className="text-sm font-medium whitespace-pre-wrap">{message.content}</p>
        </div>
        <div className="w-8 h-8 rounded-full bg-slate-900 flex-shrink-0 shadow-sm" />
      </div>
    );
  }

  const locale = resolveChatLocale(message.locale, message.language);
  const isError = message.status === 'error';
  const isClarify = message.status === 'clarify';
  const isAbstain = message.status === 'abstain';
  const isPartial = message.status === 'partial_success';

  return (
    <div className="flex justify-start items-start gap-4">
      <div className="w-8 h-8 rounded-full bg-slate-900 flex items-center justify-center flex-shrink-0 shadow-sm">
        <Sparkles className="h-4 w-4 text-white" />
      </div>
      <div className="max-w-[85%] bg-white p-6 rounded-xl rounded-tl-none border border-slate-500/10 shadow-md relative group">
        {isClarify ? (
          <div className="flex items-start gap-2 text-sm text-slate-700">
            <HelpCircle className="h-4 w-4 mt-0.5 flex-shrink-0 text-slate-500" />
            <span className="whitespace-pre-wrap">{message.content}</span>
          </div>
        ) : isAbstain ? (
          <div className="flex items-start gap-2 text-sm text-slate-600">
            <Info className="h-4 w-4 mt-0.5 flex-shrink-0 text-slate-400" aria-hidden />
            <span className="whitespace-pre-wrap">
              {abstainNotice(message.abstainReason, locale)}
            </span>
          </div>
        ) : isError ? (
          <div className="flex items-start gap-2 text-sm text-red-600">
            <AlertTriangle className="h-4 w-4 mt-0.5 flex-shrink-0" />
            <span>
              {message.errorCode
                ? streamErrorNotice(message.errorCode, locale)
                : message.content || streamErrorNotice('LLM_GENERATION_FAILED', locale)}
            </span>
          </div>
        ) : (
          <div className="text-sm leading-relaxed text-slate-900 whitespace-pre-wrap">
            {message.content ||
              (message.isStreaming
                ? streamPhaseNotice(message.streamPhase, locale)
                : '')}
            {message.isStreaming ? (
              <span className="inline-block w-1.5 h-4 ml-0.5 align-middle bg-slate-900 animate-pulse" />
            ) : null}
          </div>
        )}

        {isPartial ? (
          <div className="mt-3 flex items-center gap-2 text-xs text-amber-600">
            <AlertTriangle className="h-3.5 w-3.5 flex-shrink-0" />
            <span>{streamErrorNotice(message.errorCode, locale)}</span>
          </div>
        ) : null}

        {isError && message.retryText ? (
          <button
            onClick={() => onRetry(message.id, message.retryText as string)}
            className="mt-4 inline-flex items-center gap-1.5 text-xs font-medium text-slate-900 border border-slate-300 rounded-lg px-3 py-1.5 hover:bg-slate-50 transition-colors"
          >
            <RotateCw className="h-3.5 w-3.5" />
            Retry
          </button>
        ) : null}

        {!isError ? (
          <div className="mt-6 pt-4 border-t border-slate-500/10 flex items-center justify-between">
            <div className="flex gap-3">
              <button className="text-slate-500 hover:text-slate-900 transition-colors" title="Copy to clipboard">
                <Copy className="h-4 w-4" />
              </button>
              <button className="text-slate-500 hover:text-green-600 transition-colors" title="Helpful">
                <ThumbsUp className="h-4 w-4" />
              </button>
              <button className="text-slate-500 hover:text-red-600 transition-colors" title="Not helpful">
                <ThumbsDown className="h-4 w-4" />
              </button>
            </div>
            <span className="text-[10px] text-slate-500 font-medium italic">Verified by Agentic Flow v4.2</span>
          </div>
        ) : null}
      </div>
    </div>
  );
}
