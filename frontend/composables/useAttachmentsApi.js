import { readAttachmentDownload } from '~/utils/attachmentDownload';

export const useAttachmentsApi = () => {
  const base = `${useApiBase()}/attachments`;
  return {
    list: (account, query, signal) => $fetch(base, { query: { ...query, account }, signal, retry: 0 }),
    filters: (account, signal, kind) => $fetch(`${base}/filters`, { query: kind ? { account, kind } : { account }, signal, retry: 0 }),
    fileCheck: (account, source, signal) => $fetch(`${base}/file-check`, {
      query: { account, ...source }, signal, retry: 0, cache: 'no-store',
    }),
    localPath: (account, source, signal) => $fetch(`${base}/local-path`, {
      method: 'POST', query: { account }, body: source, signal, retry: 0,
    }),
    extract: (account, source, signal) => $fetch(`${base}/extract`, {
      method: 'POST', query: { account }, body: source, signal, retry: 0,
    }),
    text: (account, source, signal) => $fetch(`${base}/text`, { query: { account, ...source }, signal, retry: 0 }),
    contentUrl: (account, item) => `${base}/content?${new URLSearchParams({ account, username: item.username, anchor: item.id, download: 'false' })}`,
    download: async (account, item, signal) => readAttachmentDownload(await fetch(`${base}/content?${new URLSearchParams({ account, username: item.username, anchor: item.id, download: 'true' })}`, { signal })),
    voiceAudioUrl: (account, item, format = 'browser') => `${base}/voice/audio?${new URLSearchParams({ account, username: item.username, anchor: item.id, format, download: 'false' })}`,
    downloadVoiceAudio: async (account, item, format = 'wav', signal) => readAttachmentDownload(await fetch(`${base}/voice/audio?${new URLSearchParams({ account, username: item.username, anchor: item.id, format, download: 'true' })}`, { signal })),
    exportVoiceBatch: (account, body, signal) => $fetch(`${base}/voice/export`, {
      method: 'POST', query: { account }, body, signal, retry: 0,
    }),
    downloadVoiceExport: async (account, exportId, signal) => readAttachmentDownload(await fetch(`${base}/voice/export/${encodeURIComponent(exportId)}/download?${new URLSearchParams({ account })}`, { signal })),
  };
};
