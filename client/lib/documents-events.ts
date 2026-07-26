export const DOCUMENTS_CHANGED_EVENT = 'smartcope:documents-changed';

export type DocumentsChangedReason = 'upload' | 'delete' | 'manual';

export type DocumentsChangedDetail = {
  reason?: DocumentsChangedReason;
};

export function notifyDocumentsChanged(detail?: DocumentsChangedDetail): void {
  if (typeof window === 'undefined') {
    return;
  }
  window.dispatchEvent(new CustomEvent(DOCUMENTS_CHANGED_EVENT, { detail }));
}

export function subscribeDocumentsChanged(
  handler: (detail?: DocumentsChangedDetail) => void,
): () => void {
  if (typeof window === 'undefined') {
    return () => undefined;
  }

  const listener = (event: Event) => {
    const custom = event as CustomEvent<DocumentsChangedDetail | undefined>;
    handler(custom.detail);
  };

  window.addEventListener(DOCUMENTS_CHANGED_EVENT, listener);
  return () => window.removeEventListener(DOCUMENTS_CHANGED_EVENT, listener);
}
