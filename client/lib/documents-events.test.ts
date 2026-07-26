import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  DOCUMENTS_CHANGED_EVENT,
  notifyDocumentsChanged,
  subscribeDocumentsChanged,
} from '@/lib/documents-events';

describe('documents-events', () => {
  beforeEach(() => {
    const listeners = new Map<string, Set<EventListener>>();

    vi.stubGlobal('window', {
      addEventListener(type: string, listener: EventListener) {
        const bucket = listeners.get(type) ?? new Set<EventListener>();
        bucket.add(listener);
        listeners.set(type, bucket);
      },
      removeEventListener(type: string, listener: EventListener) {
        listeners.get(type)?.delete(listener);
      },
      dispatchEvent(event: Event) {
        listeners.get(event.type)?.forEach((listener) => listener(event));
        return true;
      },
    });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('notifies subscribers when documents change', () => {
    const handler = vi.fn();
    const unsubscribe = subscribeDocumentsChanged(handler);

    notifyDocumentsChanged({ reason: 'upload' });

    expect(handler).toHaveBeenCalledWith({ reason: 'upload' });
    unsubscribe();
  });

  it('uses a stable custom event name', () => {
    expect(DOCUMENTS_CHANGED_EVENT).toBe('smartcope:documents-changed');
  });
});
