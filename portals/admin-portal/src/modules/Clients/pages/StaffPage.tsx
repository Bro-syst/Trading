import { useCallback, useEffect, useState } from 'react'
import { useLocation, useNavigationType, useSearchParams } from 'react-router-dom'
import { getLocalizedApiErrorMessage } from '@/core/api/errors/getLocalizedApiErrorMessage'
import { useI18n } from '@/core/i18n/useI18n'
import {
  archiveClientUser,
  blockClientUser,
  replaceClientUserPassword,
  resetClientUserTotp,
  revokeClientUserSessions,
  unblockClientUser,
} from '@/modules/Clients/api/clientsApi'
import {
  normalizeClientOffset,
} from '@/modules/Clients/model/pagination'
import type {
  AddClientUserInput,
  ClientUserAction,
} from '@/modules/Clients/model/types'
import { useClientCommands } from '@/modules/Clients/model/useClientCommands'
import { useClientUsers } from '@/modules/Clients/model/useClientDetail'
import { useAddClientUser } from '@/modules/Clients/model/useClientMutations'
import { useOneShotPageCorrection } from '@/modules/Clients/model/useOneShotPageCorrection'
import { AddClientUserForm } from '@/modules/Clients/ui/AddClientUserForm'
import { ClientUserActions } from '@/modules/Clients/ui/ClientActions'
import { ClientStatusBadge } from '@/modules/Clients/ui/ClientStatusBadge'
import { PaginationControls } from '@/modules/Clients/ui/PaginationControls'
import { AppShell } from '@/shared/ui/AppShell'
import { ErrorSupportDetails } from '@/shared/ui/ErrorSupportDetails'

export function StaffPage() {
  const { t } = useI18n()
  const location = useLocation()
  const navigationType = useNavigationType()
  const [searchParams, setSearchParams] = useSearchParams()
  const rawUserOffset = searchParams.get('offset')
  const userOffset = normalizeClientOffset(rawUserOffset)
  const usersResource = useClientUsers(userOffset)
  const reloadUsers = usersResource.reload
  const reloadUsersOrThrow = usersResource.reloadOrThrow
  const addMutation = useAddClientUser()
  const [addOpen, setAddOpen] = useState(false)

  useEffect(() => {
    if (rawUserOffset !== String(userOffset)) {
      setSearchParams({ offset: String(userOffset) }, { replace: true })
    }
  }, [rawUserOffset, setSearchParams, userOffset])

  const correctUserPage = useCallback(
    (targetOffset: number) => {
      setSearchParams({ offset: String(targetOffset) }, { replace: true })
    },
    [setSearchParams],
  )
  const beginUserPageEpisode = useOneShotPageCorrection({
    collectionKey: 'staff',
    requestedOffset: userOffset,
    locationKey: location.key,
    navigationType,
    readyPage: usersResource.readyPage,
    onCorrect: correctUserPage,
  })

  const commands = useClientCommands(reloadUsersOrThrow)

  async function runUserAction(userId: string, action: ClientUserAction) {
    const command =
      action === 'block'
        ? () => blockClientUser(userId)
        : action === 'unblock'
          ? () => unblockClientUser(userId)
          : action === 'archive'
            ? () => archiveClientUser(userId)
            : action === 'revoke-sessions'
              ? () => revokeClientUserSessions(userId)
              : () => resetClientUserTotp(userId)
    await commands.run(
      `user:${action}:${userId}`,
      command,
      t(`clients.notice.user_${action.replace('-', '_')}`),
    )
  }

  async function runPasswordReplacement(userId: string, password: string) {
    await commands.run(
      `user:password:${userId}`,
      () => replaceClientUserPassword(userId, password),
      t('clients.notice.user_password'),
    )
  }

  async function handleAddUser(input: AddClientUserInput) {
    const created = await addMutation.run(input)
    if (!created) return
    setAddOpen(false)
    if (userOffset === 0) {
      beginUserPageEpisode(0)
      await reloadUsers()
    } else {
      beginUserPageEpisode(0)
      setSearchParams({ offset: '0' })
    }
  }

  const usersPage = usersResource.page

  return (
    <AppShell title={t('clients.users.title')}>
      <div className="mx-auto max-w-6xl space-y-4">
        {commands.notice ? (
          <div role="status" className="rounded-2xl border border-success-300 bg-success-500/10 p-4 text-sm font-medium text-success-700 dark:text-success-300">
            {commands.notice}
          </div>
        ) : null}

        {commands.error ? (
          <div role="alert" className="rounded-2xl border border-danger-300 bg-danger-500/10 p-4 text-sm text-danger-700 dark:text-danger-300">
            <div>{getLocalizedApiErrorMessage(commands.error, t, t('clients.actions.error'))}</div>
            <ErrorSupportDetails error={commands.error} className="mt-2" />
            <button
              type="button"
              onClick={() => void reloadUsers()}
              className="mt-3 rounded-xl border border-current px-3 py-2 font-semibold"
            >
              {t('clients.actions.reload')}
            </button>
          </div>
        ) : null}

        {commands.syncError ? (
          <div role="alert" className="rounded-2xl border border-warning-300 bg-warning-500/10 p-4 text-sm text-warning-800 dark:text-warning-200">
            <div className="font-semibold">{t('clients.actions.sync_error')}</div>
            <ErrorSupportDetails error={commands.syncError} className="mt-2" />
            <button
              type="button"
              disabled={commands.isReloading}
              onClick={() => void commands.retryReload()}
              className="mt-3 rounded-xl border border-current px-3 py-2 font-semibold disabled:opacity-50"
            >
              {commands.isReloading ? t('clients.actions.sync_loading') : t('clients.actions.reload')}
            </button>
          </div>
        ) : null}

        <section className="flex items-start justify-between gap-3 rounded-2xl border border-[var(--border)] p-5">
          <p className="text-sm text-[var(--text-muted)]">{t('clients.users.subtitle')}</p>
          {!addOpen && (
            <button
              type="button"
              onClick={() => {
                addMutation.clearError()
                setAddOpen(true)
              }}
              disabled={commands.syncError !== null}
              className="rounded-xl bg-[var(--primary)] px-4 py-2 text-sm font-semibold text-white"
            >
              {t('clients.users.add_toggle')}
            </button>
          )}
        </section>

        {addOpen ? (
          <AddClientUserForm
            isSubmitting={addMutation.isSubmitting}
            error={addMutation.error}
            onCancel={() => {
              addMutation.clearError()
              setAddOpen(false)
            }}
            onSubmit={handleAddUser}
          />
        ) : null}

        {usersResource.status === 'loading' ? (
          <div aria-label={t('clients.users.loading')} className="h-44 animate-pulse rounded-2xl bg-[var(--surface-muted)]" />
        ) : null}

        {usersResource.status === 'error' ? (
          <section className="rounded-2xl border border-danger-300 bg-danger-500/10 p-5 text-danger-700 dark:text-danger-300">
            <h3 className="font-bold">{t('clients.users.error_title')}</h3>
            <p className="mt-2 text-sm">
              {getLocalizedApiErrorMessage(usersResource.error, t, t('clients.users.error'))}
            </p>
            <ErrorSupportDetails error={usersResource.error} className="mt-3" />
            <button
              type="button"
              onClick={() => void reloadUsers()}
              className="mt-3 rounded-xl border border-current px-4 py-2 text-sm font-semibold"
            >
              {t('common.retry')}
            </button>
          </section>
        ) : null}

        {usersResource.status === 'ready' && usersPage ? (
          <>
            {usersPage.items.length === 0 ? (
              <section className="rounded-2xl border border-dashed border-[var(--border)] p-8 text-center">
                <h3 className="font-bold text-[var(--text)]">{t('clients.users.empty_title')}</h3>
                <p className="mt-2 text-sm text-[var(--text-muted)]">{t('clients.users.empty_subtitle')}</p>
              </section>
            ) : (
              <div className="space-y-3">
                {usersPage.items.map((user) => (
                  <article key={user.id} className="rounded-2xl border border-[var(--border)] p-5 shadow-[var(--shadow-soft)]">
                    <div className="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-2">
                          <h4 className="break-all font-bold text-[var(--text)]">{user.email}</h4>
                          <ClientStatusBadge status={user.status} />
                        </div>
                        <dl className="mt-3 grid gap-2 text-sm sm:grid-cols-3">
                          <div><dt className="text-[var(--text-muted)]">{t('common.role')}</dt><dd>{t(`clients.role.${user.roleCode}`)}</dd></div>
                          <div><dt className="text-[var(--text-muted)]">{t('clients.users.totp')}</dt><dd>{user.totpEnabled ? t('common.yes') : t('common.no')}</dd></div>
                          <div><dt className="text-[var(--text-muted)]">{t('clients.users.last_login')}</dt><dd>{user.lastLoginAt ?? t('clients.users.never')}</dd></div>
                        </dl>
                      </div>
                      <ClientUserActions
                        userId={user.id}
                        userEmail={user.email}
                        status={user.status}
                        pendingKey={commands.pendingKey}
                        disabled={commands.syncError !== null}
                        onAction={(action) => runUserAction(user.id, action)}
                        onReplacePassword={(password) => runPasswordReplacement(user.id, password)}
                      />
                    </div>
                  </article>
                ))}
              </div>
            )}
            <PaginationControls
              offset={userOffset}
              itemCount={usersPage.items.length}
              total={usersPage.total}
              disabled={false}
              onOffsetChange={(nextOffset) => {
                beginUserPageEpisode(nextOffset)
                setSearchParams({ offset: String(nextOffset) })
              }}
            />
          </>
        ) : null}
      </div>
    </AppShell>
  )
}
