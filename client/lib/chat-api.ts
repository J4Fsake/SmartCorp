import { AuthApiError, refreshSession } from './auth-api';

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? 'http://localhost:8001/api';

export type ChatStatus = 'success' | 'abstain' | 'clarify' | 'partial_success' | 'error';
export type AbstainReason = 'no_context' | 'low_confidence';

export interface ChatRequest {
  message: string;
  thread_id?: string;
  stream?: boolean;
}

export interface ChatError {
  code: string;
  message: string;
  details?: Record<string, unknown>;
}

export interface ChatCitationResponse {
  citation_no: number;
  document_id: string;
  chunk_id: string;
  page_number: number;
  source_title?: string | null;
  snippet?: string | null;
}

export interface RetrievalChunkResponse {
  chunk_id: string;
  document_id: string;
  content: string;
  page_number: number;
  normalized_score: number;
  is_fallback: boolean;
}

export interface ChatResponse {
  status: ChatStatus;
  thread_id: string;
  answer: string | null;
  citations: ChatCitationResponse[];
  retrieved_chunks: RetrievalChunkResponse[];
  partial_success: boolean;
  abstain: boolean;
  clarify: boolean;
  clarification_prompt: string | null;
  abstain_reason: AbstainReason | null;
  error: ChatError | null;
}

// Unified result handed back to page.tsx regardless of JSON vs SSE branch.
export type ChatResult = ChatResponse;

export interface AskChatbotOptions {
  threadId?: string;
  stream?: boolean;
  signal?: AbortSignal;
}

export interface AskChatbotHandlers {
  onMetadata?: (meta: { thread_id: string; citations: ChatCitationResponse[]; retrieved_chunks: RetrievalChunkResponse[] }) => void;
  onToken?: (delta: string) => void;
  onPhase?: (phase: string) => void;
  onStatus?: (status: ChatStatus) => void;
}

interface SseEvent {
  event: string;
  data: unknown;
}

// Minimal SSE parser: buffer the stream, split on the `\n\n` event boundary,
// read `event:` (default "message") and concatenated `data:` lines as JSON.
async function* parseSseStream(
  body: ReadableStream<Uint8Array>,
  signal?: AbortSignal,
): AsyncGenerator<SseEvent> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';

  try {
    while (true) {
      if (signal?.aborted) {
        throw new DOMException('Aborted', 'AbortError');
      }
      const { done, value } = await reader.read();
      if (done) {
        break;
      }
      buffer += decoder.decode(value, { stream: true });

      let boundary = buffer.indexOf('\n\n');
      while (boundary !== -1) {
        const rawEvent = buffer.slice(0, boundary);
        buffer = buffer.slice(boundary + 2);
        const parsed = parseSseBlock(rawEvent);
        if (parsed) {
          yield parsed;
        }
        boundary = buffer.indexOf('\n\n');
      }
    }
  } finally {
    reader.releaseLock();
  }
}

function parseSseBlock(rawEvent: string): SseEvent | null {
  let eventName = 'message';
  const dataLines: string[] = [];

  for (const line of rawEvent.split('\n')) {
    if (line.startsWith('event:')) {
      eventName = line.slice('event:'.length).trim();
    } else if (line.startsWith('data:')) {
      dataLines.push(line.slice('data:'.length).trimStart());
    }
  }

  if (dataLines.length === 0) {
    return null;
  }

  const dataRaw = dataLines.join('\n');
  try {
    return { event: eventName, data: JSON.parse(dataRaw) };
  } catch {
    return { event: eventName, data: dataRaw };
  }
}

function emptyResponse(threadId: string): ChatResponse {
  return {
    status: 'success',
    thread_id: threadId,
    answer: null,
    citations: [],
    retrieved_chunks: [],
    partial_success: false,
    abstain: false,
    clarify: false,
    clarification_prompt: null,
    abstain_reason: null,
    error: null,
  };
}

function toChatError(error: unknown): ChatError {
  if (error instanceof AuthApiError) {
    return { code: 'AUTH_ERROR', message: error.message, details: { status: error.status } };
  }
  if (error instanceof DOMException && error.name === 'AbortError') {
    return { code: 'ABORTED', message: 'Request was cancelled.' };
  }
  if (error instanceof Error) {
    return { code: 'NETWORK_ERROR', message: error.message };
  }
  return { code: 'UNKNOWN_ERROR', message: 'Chat request failed.' };
}

// POST /chatbot/ask with one 401→refresh→retry. Retry happens before the body
// is read so a streamed response is never half-consumed on auth failure.
async function postAskWithAuthRetry(payload: ChatRequest, signal?: AbortSignal): Promise<Response> {
  const init: RequestInit = {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    credentials: 'include',
    body: JSON.stringify(payload),
    signal,
  };

  let response = await fetch(`${API_BASE_URL}/chatbot/ask`, init);
  if (response.status === 401) {
    await refreshSession();
    response = await fetch(`${API_BASE_URL}/chatbot/ask`, init);
  }
  return response;
}

export async function askChatbot(
  message: string,
  options: AskChatbotOptions = {},
  handlers: AskChatbotHandlers = {},
): Promise<ChatResult> {
  const payload: ChatRequest = {
    message,
    thread_id: options.threadId,
    stream: options.stream ?? false,
  };

  let response: Response;
  try {
    response = await postAskWithAuthRetry(payload, options.signal);
  } catch (error) {
    return { ...emptyResponse(options.threadId ?? ''), status: 'error', error: toChatError(error) };
  }

  const contentType = response.headers.get('Content-Type') ?? '';

  if (!response.ok) {
    const errorBody = await response.json().catch(() => null);
    const message = readErrorMessage(errorBody, `Chat request failed (${response.status}).`);
    return {
      ...emptyResponse(options.threadId ?? ''),
      status: 'error',
      error: { code: `HTTP_${response.status}`, message, details: { status: response.status } },
    };
  }

  if (contentType.startsWith('text/event-stream')) {
    if (!response.body) {
      return { ...emptyResponse(options.threadId ?? ''), status: 'error', error: { code: 'NO_STREAM_BODY', message: 'Stream response had no body.' } };
    }
    return consumeStream(response.body, options, handlers);
  }

  // JSON branch: clarify / abstain / error / non-stream success.
  const json = (await response.json()) as ChatResponse;
  handlers.onStatus?.(json.status);
  return json;
}

async function consumeStream(
  body: ReadableStream<Uint8Array>,
  options: AskChatbotOptions,
  handlers: AskChatbotHandlers,
): Promise<ChatResult> {
  const result = emptyResponse(options.threadId ?? '');
  let answer = '';

  try {
    for await (const { event, data } of parseSseStream(body, options.signal)) {
      const payload = (data ?? {}) as Record<string, unknown>;
      switch (event) {
        case 'phase': {
          const phase = String(payload.phase ?? '');
          if (phase) {
            handlers.onPhase?.(phase);
          }
          break;
        }
        case 'metadata': {
          result.thread_id = String(payload.thread_id ?? result.thread_id);
          result.citations = (payload.citations as ChatCitationResponse[]) ?? [];
          result.retrieved_chunks = (payload.retrieved_chunks as RetrievalChunkResponse[]) ?? [];
          handlers.onMetadata?.({
            thread_id: result.thread_id,
            citations: result.citations,
            retrieved_chunks: result.retrieved_chunks,
          });
          break;
        }
        case 'token': {
          const delta = String(payload.delta ?? '');
          answer += delta;
          handlers.onToken?.(delta);
          break;
        }
        case 'error': {
          result.partial_success = true;
          if (payload.error && typeof payload.error === 'object') {
            result.error = payload.error as ChatError;
          }
          break;
        }
        case 'done': {
          const doneStatus = String(payload.status ?? 'success') as ChatStatus;
          result.status = doneStatus;
          result.thread_id = String(payload.thread_id ?? result.thread_id);
          result.partial_success = Boolean(payload.partial_success) || result.partial_success;
          result.answer = (payload.answer as string | null) ?? (answer || null);
          result.clarify = doneStatus === 'clarify';
          result.abstain = doneStatus === 'abstain';
          result.clarification_prompt =
            (payload.clarification_prompt as string | null) ?? null;
          result.abstain_reason =
            (payload.abstain_reason as AbstainReason | null) ?? null;
          if (payload.error && typeof payload.error === 'object') {
            result.error = payload.error as ChatError;
          }
          break;
        }
        default:
          break;
      }
    }
  } catch (error) {
    // Mid-stream failure (abort or network drop): keep whatever was streamed.
    result.answer = answer || null;
    result.status = answer ? 'partial_success' : 'error';
    result.partial_success = Boolean(answer);
    if (!result.error) {
      result.error = {
        code: 'NETWORK_INTERRUPTED',
        message:
          error instanceof Error ? error.message : 'Connection lost during streaming.',
      };
    }
    handlers.onStatus?.(result.status);
    return result;
  }

  if (!result.answer) {
    result.answer = answer || null;
  }
  handlers.onStatus?.(result.status);
  return result;
}

// --- Thread sidebar / history endpoints ---------------------------------

export interface ThreadListItem {
  id: string;
  title: string | null;
  updated_at: string;
}

export interface ThreadListResponse {
  threads: ThreadListItem[];
  total: number;
}

export interface ThreadCitation {
  citation_no: number;
  is_orphaned: boolean;
  document_id?: string | null;
  document_version_id?: string | null;
  chunk_id?: string | null;
  block_id?: string | null;
  page_number?: number | null;
  source_title?: string | null;
  snippet?: string | null;
}

export interface ThreadMessage {
  id: string;
  role: string;
  content: string;
  is_redacted: boolean;
  citations: ThreadCitation[];
  created_at: string | null;
}

export interface ThreadDetailResponse {
  id: string;
  title: string | null;
  created_at: string;
  updated_at: string;
  messages: ThreadMessage[];
  has_more: boolean;
  next_cursor: string | null;
}

async function getWithAuthRetry(path: string): Promise<Response> {
  const init: RequestInit = { method: 'GET', credentials: 'include' };
  let response = await fetch(`${API_BASE_URL}${path}`, init);
  if (response.status === 401) {
    await refreshSession();
    response = await fetch(`${API_BASE_URL}${path}`, init);
  }
  return response;
}

export async function listThreads(limit = 20, offset = 0): Promise<ThreadListResponse> {
  const response = await getWithAuthRetry(`/chatbot/threads?limit=${limit}&offset=${offset}`);
  if (!response.ok) {
    throw new AuthApiError(`Failed to load threads (${response.status}).`, response.status);
  }
  return (await response.json()) as ThreadListResponse;
}

export async function getThread(threadId: string): Promise<ThreadDetailResponse> {
  const response = await getWithAuthRetry(`/chatbot/threads/${threadId}`);
  if (!response.ok) {
    throw new AuthApiError(`Failed to load thread (${response.status}).`, response.status);
  }
  return (await response.json()) as ThreadDetailResponse;
}

function readErrorMessage(payload: unknown, fallback: string): string {
  if (!payload || typeof payload !== 'object') {
    return fallback;
  }
  const detail = (payload as { detail?: unknown }).detail;
  if (typeof detail === 'string') {
    return detail;
  }
  if (detail && typeof detail === 'object') {
    const message = (detail as { message?: unknown }).message;
    if (typeof message === 'string') {
      return message;
    }
  }
  const directError = (payload as { error?: unknown }).error;
  if (directError && typeof directError === 'object') {
    const message = (directError as { message?: unknown }).message;
    if (typeof message === 'string') {
      return message;
    }
  }
  return fallback;
}
