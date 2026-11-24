import { useContext } from 'react'
import { I18nContext } from '@/core/i18n/i18nContext'
const words = {
  ru: {
    title: 'Последовательная замена и восстановление',
    intro:
      'Это операторский порядок, а не подтверждение готовности. Сохранение токена не запускает сборщик и не настраивает webhook.',
    stop: 'Остановите прежний процесс приёма и подтвердите его остановку на хосте. Пока остановка не доказана, новый приёмник остаётся на паузе.',
    archives:
      'Сохраните старый архив и его namespace для чтения; для нового bot_id подготовьте отдельный архив с новым namespace. Совпадение имени не подтверждает совпадение внешнего чата.',
    webhook:
      'По защищённой серверной инструкции отдельно подготовьте webhook и уникальный секрет. Пока уникальность среди достижимых старых webhook и успешное применение не доказаны, приём остаётся на паузе. Не выводите секрет в кабинет или журнал.',
    pending:
      'Неизвестный результат изменения webhook и возможное позднее применение требуют отдельной сверки; прежнее свидетельство само не доказывает текущую настройку. Не переключайте webhook и не сбрасывайте ожидающие события молча.',
    verify:
      'После защищённой настройки сверьте bot_id сборщика и получите фактическое событие. Для личного чата человек заново открывает нового бота и нажимает Start. Возможен разрыв приёма; полнота входящей истории не гарантируется.',
    delivery:
      'Неначатый остаток старого бота может быть приостановлен; уже начатый HTTP нельзя отменить сменой бота. Проверьте старые unknown и поздние конфликты, прекратите допустимый остаток или подтвердите риск дубля через историю. Один внутренний чат и совпавшие названия не доказывают один внешний адрес.',
    restore:
      'После восстановления старой копии отдельно проверьте ограничения приёма и доставки. Старая копия и неполный независимый журнал не доказывают отсутствие более поздних действий. Неизвестная область остаётся на паузе до доказательств и решения по защищённой процедуре; возможность работы других адресов определяет сервер.',
  },
  en: {
    title: 'Sequential replacement and restore',
    intro:
      'This is an operator procedure, not proof of readiness. Saving a token does not start the collector or configure the webhook.',
    stop: 'Stop the previous receiving process and verify its shutdown on the host. The new receiver remains paused until shutdown is proven.',
    archives:
      'Retain the old archive and namespace for reading; prepare a separate archive with a new namespace for a new bot ID. Matching names do not prove the external chat is the same.',
    webhook:
      'Use the protected server instructions to prepare the webhook and a unique secret. Receiving remains paused until uniqueness against reachable old webhooks and successful application are proven. Do not put the secret in the portal or logs.',
    pending:
      'An unknown webhook change and possible late application require separate reconciliation; an old record alone does not prove the current configuration. Do not silently switch webhooks or discard pending events.',
    verify:
      'After protected setup, verify the collector bot ID and receive an actual event. For a private chat, the person must open the new bot and press Start again. A receiving gap is possible; incoming history may be incomplete.',
    delivery:
      'Unstarted work for the old bot may be paused; changing bots cannot cancel an HTTP request already started. Review old unknowns and late conflicts, cancel eligible remaining work or acknowledge duplicate risk in history. One internal chat or matching names do not prove one external address.',
    restore:
      'After restoring an old copy, check receiving and delivery restrictions separately. An old copy and incomplete independent log do not prove there were no later actions. Unknown scope remains paused until evidence and a decision through the protected procedure; the server determines whether other addresses can work.',
  },
} as const
export function TelegramTransitionGuide() {
  const w = words[useContext(I18nContext)?.locale ?? 'ru']
  return (
    <details>
      <summary>{w.title}</summary>
      <p>{w.intro}</p>
      <ol>
        <li>{w.stop}</li>
        <li>{w.archives}</li>
        <li>{w.webhook}</li>
        <li>{w.pending}</li>
        <li>{w.verify}</li>
        <li>{w.delivery}</li>
        <li>{w.restore}</li>
      </ol>
    </details>
  )
}
