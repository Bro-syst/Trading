import { listClientUsers } from '@/modules/Clients/api/clientsApi'
import { CLIENT_PAGE_SIZE, type ClientUser } from '@/modules/Clients/model/types'
import { useClientPageResource } from '@/modules/Clients/model/useClientPageResource'

function loadStaffPage(offset: number, signal?: AbortSignal) {
  return listClientUsers(CLIENT_PAGE_SIZE, offset, signal)
}

export function useClientUsers(offset: number) {
  return useClientPageResource<ClientUser>({
    collectionKey: 'staff',
    requestedOffset: offset,
    load: loadStaffPage,
  })
}
