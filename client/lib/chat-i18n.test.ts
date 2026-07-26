import { describe, expect, it } from 'vitest';

import {
  abstainNotice,
  resolveChatLocale,
  streamErrorNotice,
  t,
  type StreamErrorCode,
} from './chat-i18n';

const STREAM_CODES: StreamErrorCode[] = [
  'LLM_QUOTA_EXHAUSTED',
  'LLM_STREAM_TIMEOUT',
  'LLM_GENERATION_FAILED',
  'NETWORK_INTERRUPTED',
];

describe('chat-i18n stream.error notices', () => {
  it.each(STREAM_CODES)('maps %s to distinct EN and VI strings', (code) => {
    const en = streamErrorNotice(code, 'en');
    const vi = streamErrorNotice(code, 'vi');
    expect(en).toBe(t(`stream.error.${code}`, 'en'));
    expect(vi).toBe(t(`stream.error.${code}`, 'vi'));
    expect(en.length).toBeGreaterThan(0);
    expect(vi.length).toBeGreaterThan(0);
    expect(en).not.toBe(vi);
  });

  it('falls back to LLM_GENERATION_FAILED when code is absent', () => {
    expect(streamErrorNotice(undefined, 'en')).toBe(
      t('stream.error.LLM_GENERATION_FAILED', 'en'),
    );
    expect(streamErrorNotice(null, 'vi')).toBe(
      t('stream.error.LLM_GENERATION_FAILED', 'vi'),
    );
  });

  it('keeps NETWORK_INTERRUPTED distinct from LLM_STREAM_TIMEOUT', () => {
    expect(streamErrorNotice('NETWORK_INTERRUPTED', 'en')).not.toBe(
      streamErrorNotice('LLM_STREAM_TIMEOUT', 'en'),
    );
    expect(streamErrorNotice('NETWORK_INTERRUPTED', 'vi')).not.toBe(
      streamErrorNotice('LLM_STREAM_TIMEOUT', 'vi'),
    );
  });
});

describe('chat-i18n abstain notices', () => {
  it('uses abstain.low_confidence for both locales', () => {
    expect(abstainNotice('low_confidence', 'en')).toBe(t('abstain.low_confidence', 'en'));
    expect(abstainNotice('low_confidence', 'vi')).toBe(t('abstain.low_confidence', 'vi'));
  });

  it('uses abstain.no_context for both locales', () => {
    expect(abstainNotice('no_context', 'en')).toBe(t('abstain.no_context', 'en'));
    expect(abstainNotice('no_context', 'vi')).toBe(t('abstain.no_context', 'vi'));
  });
});

describe('resolveChatLocale', () => {
  it('prefers explicit locale then language fallback', () => {
    expect(resolveChatLocale('vi', 'en')).toBe('vi');
    expect(resolveChatLocale(undefined, 'vi')).toBe('vi');
    expect(resolveChatLocale(undefined, 'en')).toBe('en');
  });
});
