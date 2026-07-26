import type { LucideIcon } from 'lucide-react';
import type { ChatStatus, ChatCitationResponse, AbstainReason } from './chat-api';

// Real chat message held in page.tsx state.
export interface ChatUiMessage {
  id: string;
  role: 'user' | 'ai';
  content: string;
  status?: ChatStatus;
  abstainReason?: AbstainReason | null;
  citations?: ChatCitationResponse[];
  isStreaming?: boolean;
  error?: boolean;
  /** Backend/client stream error.code for locale-aware notices. */
  errorCode?: string | null;
  /** Optional UI locale override (`vi` | `en`). */
  locale?: string | null;
  /** Router-detected language when locale setting is unavailable. */
  language?: string | null;
  /** Pipeline phase id while waiting for first token (stream.phase.*). */
  streamPhase?: string | null;
  // The user text that produced this assistant turn, kept so an error turn can retry.
  retryText?: string;
}

export interface KpiMetric {
  id: string;
  title: string;
  value: string | number;
  changeLabel?: string;
  changeType?: 'positive' | 'warning' | 'neutral' | 'status';
  icon: LucideIcon;
  iconWrapperClass: string;
  iconClass: string;
  statusText?: string;
}

export interface DocumentStat {
  id: string;
  title: string;
  tags: string[];
  icon: LucideIcon;
  iconWrapperClass: string;
  iconClass: string;
  views: number;
  trendPercentage: number;
  trendType: 'up' | 'down' | 'steady';
  sparklinePath: string;
}

export interface ActivityUpdate {
  id: string;
  title: string;
  author: string;
  time: string;
  icon: LucideIcon;
  iconWrapperClass: string;
  iconClass: string;
}

export interface QueueItemData {
  id: string;
  name: string;
  size: string;
  progress: number;
  status: 'uploading' | 'parsing' | 'chunking' | 'embedding' | 'indexed';
  type: 'pdf' | 'docx';
  activeSteps: string[];
}