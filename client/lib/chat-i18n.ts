/**
 * Locale-aware chatbot notices (stream errors + abstain).
 * Spec keys: stream.error.*, abstain.*
 */

export type ChatLocale = 'vi' | 'en';

export type StreamErrorCode =
  | 'LLM_QUOTA_EXHAUSTED'
  | 'LLM_STREAM_TIMEOUT'
  | 'LLM_GENERATION_FAILED'
  | 'NETWORK_INTERRUPTED';

export type StreamPhaseId =
  | 'contextualize'
  | 'route'
  | 'retrieve'
  | 'rerank'
  | 'grade'
  | 'rewrite'
  | 'clarify'
  | 'fallback'
  | 'generate';

export type AbstainI18nKey = 'abstain.no_context' | 'abstain.low_confidence';

export type ChatI18nKey =
  | `stream.error.${StreamErrorCode}`
  | `stream.phase.${StreamPhaseId}`
  | AbstainI18nKey;

const MESSAGES: Record<ChatLocale, Record<ChatI18nKey, string>> = {
  en: {
    'stream.phase.contextualize': 'Understanding your question…',
    'stream.phase.route': 'Determining intent…',
    'stream.phase.retrieve': 'Searching documents…',
    'stream.phase.rerank': 'Ranking results…',
    'stream.phase.grade': 'Evaluating relevance…',
    'stream.phase.rewrite': 'Refining search…',
    'stream.phase.clarify': 'Preparing clarification…',
    'stream.phase.fallback': 'Checking available context…',
    'stream.phase.generate': 'Generating answer…',
    'stream.error.LLM_QUOTA_EXHAUSTED':
      'AI quota exhausted — answer may be incomplete.',
    'stream.error.LLM_STREAM_TIMEOUT':
      'Response timed out — answer may be incomplete.',
    'stream.error.LLM_GENERATION_FAILED':
      'Answer may be incomplete — generation was interrupted.',
    'stream.error.NETWORK_INTERRUPTED':
      'Connection lost — answer may be incomplete.',
    'abstain.no_context':
      "I couldn't find any documents you have access to that cover this. Try rephrasing or asking about something else.",
    'abstain.low_confidence':
      "I found some material but wasn't confident enough to answer reliably. Try adding more detail to your question.",
  },
  vi: {
    'stream.phase.contextualize': 'Đang hiểu câu hỏi của bạn…',
    'stream.phase.route': 'Đang xác định ý định…',
    'stream.phase.retrieve': 'Đang tìm tài liệu…',
    'stream.phase.rerank': 'Đang xếp hạng kết quả…',
    'stream.phase.grade': 'Đang đánh giá mức độ liên quan…',
    'stream.phase.rewrite': 'Đang tinh chỉnh tìm kiếm…',
    'stream.phase.clarify': 'Đang chuẩn bị câu hỏi làm rõ…',
    'stream.phase.fallback': 'Đang kiểm tra ngữ cảnh khả dụng…',
    'stream.phase.generate': 'Đang tạo câu trả lời…',
    'stream.error.LLM_QUOTA_EXHAUSTED':
      'Hạn mức AI đã hết, câu trả lời có thể chưa đầy đủ.',
    'stream.error.LLM_STREAM_TIMEOUT':
      'Phản hồi bị gián đoạn do quá thời gian, câu trả lời có thể chưa đầy đủ.',
    'stream.error.LLM_GENERATION_FAILED':
      'Câu trả lời có thể chưa đầy đủ — quá trình tạo bị gián đoạn.',
    'stream.error.NETWORK_INTERRUPTED':
      'Mất kết nối mạng, câu trả lời có thể chưa đầy đủ.',
    'abstain.no_context':
      'Tôi không tìm thấy tài liệu bạn có quyền truy cập liên quan đến câu hỏi này. Hãy thử diễn đạt lại hoặc hỏi chủ đề khác.',
    'abstain.low_confidence':
      'Tôi tìm thấy một số nội dung nhưng chưa đủ tin cậy để trả lời. Hãy bổ sung thêm chi tiết cho câu hỏi.',
  },
};

const STREAM_PHASE_IDS: ReadonlySet<string> = new Set([
  'contextualize',
  'route',
  'retrieve',
  'rerank',
  'grade',
  'rewrite',
  'clarify',
  'fallback',
  'generate',
]);

const STREAM_ERROR_CODES: ReadonlySet<string> = new Set([
  'LLM_QUOTA_EXHAUSTED',
  'LLM_STREAM_TIMEOUT',
  'LLM_GENERATION_FAILED',
  'NETWORK_INTERRUPTED',
]);

/** Prefer explicit locale; else browser/navigator; else `en`. */
export function resolveChatLocale(
  preferred?: string | null,
  fallbackLanguage?: string | null,
): ChatLocale {
  const candidates = [preferred, fallbackLanguage];
  for (const value of candidates) {
    if (!value) continue;
    const lowered = value.toLowerCase();
    if (lowered === 'vi' || lowered.startsWith('vi-') || lowered.startsWith('vi_')) {
      return 'vi';
    }
    if (lowered === 'en' || lowered.startsWith('en-') || lowered.startsWith('en_')) {
      return 'en';
    }
  }
  if (typeof navigator !== 'undefined' && navigator.language) {
    if (navigator.language.toLowerCase().startsWith('vi')) {
      return 'vi';
    }
  }
  return 'en';
}

export function t(key: ChatI18nKey, locale: ChatLocale = 'en'): string {
  return MESSAGES[locale][key] ?? MESSAGES.en[key];
}

export function streamPhaseNotice(
  phase: string | null | undefined,
  locale: ChatLocale,
): string {
  const id = STREAM_PHASE_IDS.has(phase ?? '')
    ? (phase as StreamPhaseId)
    : 'generate';
  return t(`stream.phase.${id}`, locale);
}

export function streamErrorNotice(
  errorCode: string | null | undefined,
  locale: ChatLocale,
): string {
  const code = STREAM_ERROR_CODES.has(errorCode ?? '')
    ? (errorCode as StreamErrorCode)
    : 'LLM_GENERATION_FAILED';
  return t(`stream.error.${code}`, locale);
}

export function abstainNotice(
  reason: string | null | undefined,
  locale: ChatLocale,
): string {
  if (reason === 'no_context') {
    return t('abstain.no_context', locale);
  }
  if (reason === 'low_confidence') {
    return t('abstain.low_confidence', locale);
  }
  return locale === 'vi'
    ? 'Tôi chưa đủ thông tin để trả lời câu hỏi đó.'
    : "I don't have enough information to answer that.";
}
