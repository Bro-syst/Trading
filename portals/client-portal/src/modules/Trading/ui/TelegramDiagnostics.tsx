import { useContext, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { safeErrorMessage } from '@/core/api/errors'
import { I18nContext } from '@/core/i18n/i18nContext'
import { getTelegramCandidates } from '../api/telegramCandidatesApi'

const messages = {
  ru: {
    title: 'Диагностика кандидатов',
    warning:
      'Это только кандидаты из доступных событий, не полный список чатов или полная история. Отсутствие события не означает отсутствия чата. Этот просмотр не создаёт привязку.',
    help: 'Проверьте, что бот добавлен в группу, имеет необходимые права и что privacy mode допускает нужные события. Отправьте команду, адресованную боту. Для личного чата сначала начните диалог с ботом.',
    unavailable: 'Архив недоступен; список кандидатов сейчас нельзя проверить.',
    unconfigured: 'Архив не настроен; список кандидатов сейчас нельзя проверить.',
    loading: 'Загрузка кандидатов…',
    empty: 'На этой странице нет записанных кандидатов.',
    retry: 'Повторить чтение',
    next: 'Следующая страница',
    previous: 'Предыдущая страница',
    reset: 'Вернуться к первой странице',
    more: 'Доступна следующая страница.',
    id: 'ID чата',
    candidate: 'ID кандидата',
    titleUnknown: 'Название неизвестно',
    provenance: 'Происхождение',
    identity: 'Идентичность',
    unknown: 'Неизвестно',
    confirmed: 'Подтверждена',
    mismatch: 'Не совпадает',
    archive: 'Архив',
    observer: 'ID наблюдавшего бота',
    observation: 'ID наблюдения',
    run: 'ID запуска',
    confirmedAt: 'Время подтверждения',
    last: 'Последнее событие',
    type: 'Тип чата',
    state: 'Состояние кандидата',
    unbound: 'Не привязан',
    unavailableState: 'Недоступен',
    conflict: 'Конфликт',
    bound: 'Привязан',
    group: 'Группа',
    supergroup: 'Супергруппа',
    private: 'Личный',
    other: 'Другой',
  },
  en: {
    title: 'Candidate diagnostics',
    warning:
      'These are candidates from available events, not a complete chat list or history. No event does not mean the chat is absent. Viewing does not create a binding.',
    help: 'Check that the bot is in the group, has the necessary permissions, and privacy mode permits the required events. Send a command addressed to the bot. For a private chat, first start a conversation with the bot.',
    unavailable: 'The archive is unavailable; candidates cannot currently be checked.',
    unconfigured: 'The archive is not configured; candidates cannot currently be checked.',
    loading: 'Loading candidates…',
    empty: 'There are no recorded candidates on this page.',
    retry: 'Retry reading',
    next: 'Next page',
    previous: 'Previous page',
    reset: 'Return to first page',
    more: 'A next page is available.',
    id: 'Chat ID',
    candidate: 'Candidate ID',
    titleUnknown: 'Title unknown',
    provenance: 'Provenance',
    identity: 'Identity',
    unknown: 'Unknown',
    confirmed: 'Confirmed',
    mismatch: 'Mismatch',
    archive: 'Archive',
    observer: 'Observer bot ID',
    observation: 'Observation ID',
    run: 'Run ID',
    confirmedAt: 'Confirmation time',
    last: 'Last event',
    type: 'Chat type',
    state: 'Candidate state',
    unbound: 'Unbound',
    unavailableState: 'Unavailable',
    conflict: 'Conflict',
    bound: 'Bound',
    group: 'Group',
    supergroup: 'Supergroup',
    private: 'Private',
    other: 'Other',
  },
} as const
export function TelegramDiagnostics({ archiveAccess }: { archiveAccess: string }) {
  const i18n = useContext(I18nContext)
  const w = messages[i18n?.locale ?? 'ru']
  const [cursors, setCursors] = useState<(string | null)[]>([null])
  const cursor = cursors[cursors.length - 1]
  const available = archiveAccess === 'available'
  const query = useQuery({
    queryKey: ['telegram', 'candidates', cursor],
    queryFn: ({ signal }) => getTelegramCandidates(cursor, signal),
    enabled: available,
    retry: false,
  })
  const label = (key: string) =>
    key === 'unavailable' ? w.unavailableState : ((w as Record<string, string>)[key] ?? w.unknown)
  return (
    <section aria-labelledby="telegram-diagnostics-title">
      <h3 id="telegram-diagnostics-title">{w.title}</h3>
      <p>{w.warning}</p>
      <p>{w.help}</p>
      {!available && <p role="status">{archiveAccess === 'unconfigured' ? w.unconfigured : w.unavailable}</p>}
      {available && query.isPending && <p role="status">{w.loading}</p>}
      {available && query.isError && (
        <>
          <p role="alert">{safeErrorMessage(query.error, 'general', i18n?.t)}</p>
          <button type="button" onClick={() => void query.refetch()}>
            {w.retry}
          </button>
          {cursors.length > 1 && (
            <button type="button" onClick={() => setCursors([null])}>
              {w.reset}
            </button>
          )}
        </>
      )}
      {available && !query.isError && query.data && (
        <>
          {query.data.items.length === 0 && <p>{w.empty}</p>}
          <ul>
            {query.data.items.map((item) => (
              <li key={item.bindingId}>
                <strong>{item.telegramTitle ?? w.titleUnknown}</strong>
                <dl>
                  <dt>{w.id}</dt>
                  <dd>{item.telegramChatId}</dd>
                  <dt>{w.candidate}</dt>
                  <dd>{item.bindingId}</dd>
                  <dt>{w.type}</dt>
                  <dd>{label(item.chatType)}</dd>
                  <dt>{w.state}</dt>
                  <dd>{label(item.state)}</dd>
                  <dt>{w.last}</dt>
                  <dd>{item.lastSeenAt ?? w.unknown}</dd>
                  <dt>
                    {w.provenance}: {w.identity}
                  </dt>
                  <dd>{label(item.provenance?.identity ?? 'unknown')}</dd>
                  <dt>{w.archive}</dt>
                  <dd>{item.provenance?.archiveNamespace ?? w.unknown}</dd>
                  <dt>{w.observation}</dt>
                  <dd>{item.provenance?.observationId ?? w.unknown}</dd>
                  <dt>{w.run}</dt>
                  <dd>{item.provenance?.runId ?? w.unknown}</dd>
                  {item.provenance?.identity === 'confirmed' && (
                    <>
                      <dt>{w.confirmedAt}</dt>
                      <dd>{item.provenance.confirmedAt ?? w.unknown}</dd>
                      <dt>{w.observer}</dt>
                      <dd>{item.provenance.observerBotId ?? w.unknown}</dd>
                    </>
                  )}
                </dl>
              </li>
            ))}
          </ul>
          {query.data.nextCursor !== null && <p>{w.more}</p>}
          {cursors.length > 1 && (
            <button type="button" onClick={() => setCursors((old) => old.slice(0, -1))}>
              {w.previous}
            </button>
          )}
          {query.data.nextCursor !== null && (
            <button type="button" onClick={() => setCursors((old) => [...old, query.data.nextCursor])}>
              {w.next}
            </button>
          )}
          <button type="button" onClick={() => void query.refetch()}>
            {w.retry}
          </button>
        </>
      )}
    </section>
  )
}
