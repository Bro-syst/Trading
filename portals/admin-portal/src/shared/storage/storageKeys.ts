const STORAGE_NAMESPACE = 'otc_admin_portal'

export function getStorageKey(key: string) {
  return `${STORAGE_NAMESPACE}:${key}`
}
