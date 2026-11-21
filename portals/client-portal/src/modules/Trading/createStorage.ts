export function createStorageKeys(accountId: string, userId: string) {
  const suffix = `${encodeURIComponent(accountId)}:${encodeURIComponent(userId)}`
  return {
    pending: `trading-create-pending-v2:${suffix}`,
    draft: `trading-create-draft-v2:${suffix}`,
    result: `trading-create-result-v2:${suffix}`,
    attachments: `trading-create-attachments-v1:${suffix}`,
    attachmentResultPrefix: `trading-create-attachment-result-v1:${suffix}:`,
  }
}
