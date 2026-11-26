import { createFeed } from './feed.mjs';
import { createEditor } from './editor.mjs';
import { createApproval } from './approval.mjs';
import { validateResponse } from './response-validation.mjs';

const names = {
  session_expired: 'Сессия завершилась. Войдите снова.',
  forbidden: 'Действие запрещено.',
  not_found: 'Запись не найдена.',
  archive_unavailable: 'Архив недоступен. Проверьте подключение и повторите.',
  stale_revision: 'Данные изменились. Перечитайте текущую версию.',
  snapshot_changed: 'Выбранные данные изменились. Подготовьте новый снимок.',
  idempotency_conflict: 'Ключ уже использован для другого действия.',
  blocked: 'Действие заблокировано. Проверьте поля, связи и открытые вопросы.',
  busy: 'Материалы сейчас обрабатываются. Повторите позже.',
  server_unavailable: 'Целевой сервер недоступен. Проверьте подключение.',
  agent_unavailable: 'Разбор моделью отключён или недоступен. Можно заполнить позицию вручную.',
  unsupported_capability: 'Сервер не поддерживает обязательные команды записи.',
  target_changed: 'Изменился целевой экземпляр. Проверьте привязку.',
  result_too_large: 'Ответ превышает допустимый размер.',
  rate_limited: 'Слишком много попыток. Повторите позже.',
  invalid_input: 'Проверьте заполненные поля.',
  target_platform_unsupported: 'Для записи нужен чат приложения на платформе Telegram. Выберите другой чат.',
  empty_input: 'Добавьте текст или файл.',
  file_too_large: 'Файл больше 20 МБ.',
  file_type_unsupported: 'Поддерживаются только PDF, PNG и JPEG.',
};
const byId = id => document.getElementById(id);
const workspace = byId('workspace');
const loginPanel = byId('login-panel');
const loginForm = byId('login-form');
const logout = byId('logout');
const notice = byId('notice');
let csrf = null;
let sourceKind = 'telegram';
let routeSequence = 0;
let recordsTask = null;

function notify(value) {
  notice.textContent = value?.message ?? String(value ?? '');
  notice.hidden = !notice.textContent;
}

class LocalError extends Error {
  constructor(status, detail) {
    super(names[detail?.code] ?? (status ? `Не удалось выполнить действие (HTTP ${status}).` : 'Локальный сервис недоступен.'));
    this.status = status;
    this.code = detail?.code;
    this.fields = detail?.fields;
  }
}

// `raw` sends one file as the request body; `validate: false` is for the intake routes, which are
// an extension outside the generated contract and are checked by their own module.
async function api(path, {method = 'GET', body, key, raw, name, validate = true} = {}) {
  const headers = {'Accept': 'application/json'};
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  if (raw !== undefined) {
    headers['Content-Type'] = 'application/octet-stream';
    headers['X-File-Name'] = encodeURIComponent(name || 'file');
  }
  if (method !== 'GET' && csrf) headers['X-CSRF-Token'] = csrf;
  if (key) headers['Idempotency-Key'] = key;
  const sourceReview = sourceKind === 'whatsapp' && (/^\/tasks\/[0-9a-f-]+\/prepare$/i.test(path) && method === 'POST' || /^\/tasks\/[0-9a-f-]+\/snapshots\/[0-9a-f-]+\/sources\/[0-9a-f-]+\/raw-preview$/i.test(path) && method === 'GET');
  const sourceMapping = sourceKind === 'whatsapp' && /^\/mappings(?:\/history|\/reconcile-restore)?(?:\?|$)/.test(path);
  const sourceRead = sourceKind === 'whatsapp' && method === 'GET' && (/^\/chats(?:\?|$)/.test(path) || /^\/chats\/[0-9a-f-]+\/messages(?:\?|$)/i.test(path) || /^\/tasks\/[0-9a-f-]+\/claim-composition(?:\?|$)/i.test(path));
  let reply;
  try {
    reply = await fetch((sourceRead || sourceMapping || sourceReview ? '/local/v2' : '/local/v1') + path, {
      method, headers, body: raw !== undefined ? raw : body === undefined ? undefined : JSON.stringify(body),
      credentials: 'same-origin', cache: 'no-store', redirect: 'error',
    });
  } catch {
    throw new LocalError(0);
  }
  const value = await reply.json().catch(() => null);
  if (!reply.ok && reply.status === 401 && path !== '/login') showSignIn();
  if (sourceReview && reply.ok) {
    if (!value || value.schema_version !== 2 || value.source !== 'whatsapp') throw new Error('Локальный сервис вернул данные, не соответствующие контракту.');
    if (method === 'POST') {
      if (!value.snapshot || !value.snapshot.source_identity || value.snapshot.source_identity.platform !== 'whatsapp' || !Array.isArray(value.snapshot.positions) || !Array.isArray(value.blocking) || !Array.isArray(value.warnings)) throw new Error('Локальный сервис вернул данные, не соответствующие контракту.');
    } else {
      if (value.source_hash_profile !== 'waha-event-v1' || typeof value.raw_event_json !== 'string' || typeof value.source_hash !== 'string') throw new Error('Локальный сервис вернул данные, не соответствующие контракту.');
      value.raw_update_json = value.raw_event_json; value.raw_update_sha256 = value.source_hash;
    }
  } else if (sourceMapping && reply.ok) {
    if (!value || value.schema_version !== 2 || value.source !== 'whatsapp' || (method === 'POST' ? !value.mapping : !Array.isArray(value.items))) throw new Error('Локальный сервис вернул данные, не соответствующие контракту.');
  } else if (sourceRead && reply.ok) {
    if (!value || value.schema_version !== 2 || value.source !== 'whatsapp' || !(value.next_cursor === null || typeof value.next_cursor === 'string')) throw new Error('Локальный сервис вернул данные, не соответствующие контракту.');
    if (/^\/tasks\//.test(path)) {
      if (!Array.isArray(value.members) || !Array.isArray(value.problems) || typeof value.component_fingerprint !== 'string') throw new Error('Локальный сервис вернул данные, не соответствующие контракту.');
      value.problems = value.problems.map(p => ({type:'other', member_chat_id:'', member_message_id:p.message_id || '', attachment_state:null}));
    } else if (!Array.isArray(value.items)) throw new Error('Локальный сервис вернул данные, не соответствующие контракту.');
    else if (/^\/chats(?:\?|$)/.test(path)) {
      if (!Array.isArray(value.archive_problems) || value.archive_problems.some(x => typeof x !== 'string') || value.items.some(x => !x || typeof x.id !== 'string' || typeof x.source_chat_id !== 'string')) throw new Error('Локальный сервис вернул данные, не соответствующие контракту.');
      value.items = value.items.map(x => ({...x, source: 'whatsapp'}));
    } else {
      if (value.items.some(x => !x || typeof x.id !== 'string' || typeof x.source_version_id !== 'string' || !Array.isArray(x.relations) || !Array.isArray(x.attachments))) throw new Error('Локальный сервис вернул данные, не соответствующие контракту.');
      value.items = value.items.map(x => ({...x, source: 'whatsapp', order_fingerprint: null, order_candidate: false,
        local_relations: x.relations.map(r => ({kind:r.type, local_chat_id:null, local_message_id:r.target_message_id, state:r.state === 'resolved' ? 'resolved' : 'unavailable'})),
        relations: {replies:x.relations.filter(r => r.type === 'reply'), album_id:null, forward:null, channel_post:false}}));
    }
  } else if (!reply.ok ? !validateResponse(method, path, value, false) : validate && !validateResponse(method, path, value, true)) {
    throw new Error('Локальный сервис вернул данные, не соответствующие контракту.');
  }
  if (!reply.ok) throw new LocalError(reply.status, value);
  return value;
}

const feed = createFeed({api, onTask, notify, onNavigate: openChat, canLeave: confirmLeave, taskOpen: () => !editor.element.hidden,
  manualIntake: () => sourceKind === 'telegram'});
const editor = createEditor({api, onPrepare: (task, ids, materials, options) => approval.open(task, ids, materials, options), notify,
  onClose: task => { if (confirmLeave()) openChat(task.chat_id); }});
const approval = createApproval({api, notify, onSaved: async () => {
  try {
    await Promise.all([feed.refresh(), editor.refresh()]);
  } catch (error) {
    notify(error);
  }
}});
byId('feed-slot').append(feed.element);
// On a wide screen the selection bar stays in the right column while the feed scrolls; on a narrow one it sits under the feed.
const wideScreen = matchMedia('(min-width: 1001px)');
const placeSelection = () => { if (wideScreen.matches) byId('selection-slot').append(feed.selectionElement); else feed.dockSelection(); };
placeSelection();
wideScreen.addEventListener('change', placeSelection);
byId('editor-slot').append(editor.element);
byId('approval-slot').append(approval.element);

function showSignIn() {
  routeSequence++;
  csrf = null;
  workspace.hidden = true;
  logout.hidden = true;
  loginPanel.hidden = false;
  feed.stop?.();
  editor.stop?.();
  approval.stop?.();
  stopCollectorLight();
  byId('password').focus();
}

const routePattern = /^\/chats\/([0-9a-f-]{36})(?:\/tasks\/([0-9a-f-]{36}))?$/i;
// The address of what is on the screen: "back" that the operator cancels returns to it.
let shownPath = location.pathname;
function writeRoute(path) {
  if (location.pathname !== path) history.pushState(null, '', path);
  shownPath = path;
}

// Leaving the open task (closing it, another task, another chat, "back") asks first when the operator's edits are unsaved.
// They stay in this tab and come back when the task is opened again; only a reload or a closed tab loses them.
const LEAVE_TEXT = 'В открытой задаче есть несохранённые правки. Они останутся в этой вкладке до перезагрузки страницы. Закрыть задачу?';
function confirmLeave(nextTaskId = null) {
  if (editor.element.hidden || (nextTaskId && nextTaskId === recordsTask?.id) || !editor.hasUnsaved()) return true;
  return window.confirm(LEAVE_TEXT);
}

function clearRecords() {
  recordsTask = null;
  byId('records').hidden = true;
  byId('record-list').replaceChildren();
}

function openChat(chatId) {
  routeSequence++;
  clearRecords();
  approval.close();
  editor.stop?.();
  editor.element.hidden = true;
  byId('task-placeholder').hidden = false;
  writeRoute('/chats/' + chatId);
}

async function onTask(task, materials = [], options = {}) {
  clearRecords();
  recordsTask = task;
  byId('records').hidden = false;
  approval.close();
  writeRoute(`/chats/${task.chat_id}/tasks/${task.id}`);
  byId('task-placeholder').hidden = true;
  editor.element.hidden = false;
  try {
    await editor.load(task, materials);
    // On a narrow screen the work area is below the feed: bring it into view once it has its content.
    editor.element.scrollIntoView?.({block: 'start'});
    if (options.analyze) await editor.analyze();
  } catch (error) {
    notify(error);
  }
}

async function openRoute() {
  const sequence = ++routeSequence;
  shownPath = location.pathname;
  clearRecords();
  approval.close();
  editor.stop?.();
  editor.element.hidden = true;
  byId('task-placeholder').hidden = false;
  const match = location.pathname.match(routePattern);
  await feed.load(match?.[1]);
  if (!match?.[2] || sequence !== routeSequence) return;
  const detail = await api('/tasks/' + match[2]);
  if (sequence !== routeSequence) return;
  if (detail.task.chat_id !== match[1]) throw new LocalError(404);
  await onTask(detail.task);
}

// The collector status light: one cheap read every 30 seconds while the page is visible.
const collectorLight = byId('collector-status');
const collectorText = {
  available: ['Порт отвечает', 'Порт сборщика отвечает. Туннель, webhook и полнота архива не подтверждены.'],
  unavailable: ['Порт не отвечает', 'Соединение с портом отклонено. Проверьте процесс и параметр --collector-port.'],
  unknown: ['Порт: неизвестно', 'Не удалось проверить порт сборщика.'],
};
let collectorTimer = null;
function showCollector(state, observedAt) {
  const [label, hint] = collectorText[state] ?? collectorText.unknown;
  collectorLight.dataset.state = collectorText[state] ? state : 'unknown';
  collectorLight.querySelector('em').textContent = label;
  const time = observedAt ? new Date(observedAt).toLocaleTimeString('ru-RU') : null;
  collectorLight.title = time ? `${hint} Проверено в ${time}.` : hint;
  collectorLight.hidden = false;
}
async function refreshCollector() {
  if (!csrf) return;
  const session = csrf;
  try {
    const signals = await api('/diagnostics');
    if (session === csrf) showCollector(signals.collector?.state, signals.collector?.observed_at);
  } catch {
    if (session === csrf) showCollector('unknown', null);
  }
}
function startCollectorLight() {
  refreshCollector();
  if (!collectorTimer) collectorTimer = setInterval(() => { if (document.visibilityState !== 'hidden') refreshCollector(); }, 30000);
}
function stopCollectorLight() {
  if (collectorTimer) clearInterval(collectorTimer);
  collectorTimer = null;
  collectorLight.hidden = true;
}

async function enter(session) {
  csrf = session.csrf_token;
  const sourceResponse = await fetch('/local/v2/source', {credentials:'same-origin', cache:'no-store'});
  const source = sourceResponse.ok ? await sourceResponse.json() : null;
  if (!source || source.schema_version !== 2 || !['telegram','whatsapp'].includes(source.source)) throw new Error('Не удалось определить источник архива.');
  sourceKind = source.source;
  notify('');
  loginPanel.hidden = true;
  logout.hidden = false;
  workspace.hidden = false;
  startCollectorLight();
  await openRoute();
}

loginForm.addEventListener('submit', async event => {
  event.preventDefault();
  const password = byId('password');
  const button = loginForm.querySelector('button');
  button.disabled = true;
  try {
    const session = await api('/login', {method: 'POST', body: {password: password.value}});
    await enter(session);
  } catch (error) {
    // On the sign-in form a 401 means a wrong password, not an expired session.
    notify(error?.status === 401 ? 'Неверный пароль. Пароль указан в credentials.txt каталога испытания; браузер мог подставить старый.' : error);
  } finally {
    password.value = '';
    button.disabled = false;
  }
});
logout.addEventListener('click', async () => {
  try {
    await api('/logout', {method: 'POST'});
    clearRecords();
    approval.close();
    writeRoute('/');
    showSignIn();
    notify('');
  } catch (error) {
    notify(error);
  }
});
const recordStates = {
  completed: 'Записано и сверено', queued: 'В очереди', running: 'Выполняется',
  partial: 'Частично записано', unknown: 'Нужна сверка', failed: 'Запись отклонена',
};
async function loadRecords(task, cursor = null) {
  const query = new URLSearchParams({task_id: task.id, limit: '10'});
  if (cursor) query.set('cursor', cursor);
  const result = await api('/submissions?' + query);
  if (recordsTask?.id !== task.id) return;
  const list = byId('record-list');
  if (!cursor) list.replaceChildren();
  if (!result.items.length) {
    const empty = document.createElement('p');
    empty.textContent = 'Попыток записи пока нет.';
    list.append(empty);
  }
  for (const item of result.items) {
    const row = document.createElement('button');
    row.type = 'button';
    row.className = 'task-item';
    const names = item.positions.map(position => position.readback?.card?.company?.name).filter(Boolean);
    row.textContent = [names.join(', '), recordStates[item.state] ?? item.state].filter(Boolean).join(' · ');
    row.addEventListener('click', () => approval.openSubmission(task, item.id, item.positions.map(position => position.position_id)).catch(notify));
    list.append(row);
  }
  if (result.next_cursor) {
    const more = document.createElement('button');
    more.type = 'button';
    more.className = 'button-secondary';
    more.textContent = 'Показать ещё';
    more.addEventListener('click', () => loadRecords(task, result.next_cursor).then(() => more.remove()).catch(notify));
    list.append(more);
  }
}
byId('load-records').addEventListener('click', () => {
  if (recordsTask) loadRecords(recordsTask).catch(notify);
});

let diagnosticsRead = 0;
async function refreshDiagnostics() {
  const read = ++diagnosticsRead;
  const session = csrf;
  const section = byId('diagnostic-signals');
  section.textContent = 'Читаем сведения…';
  try {
    const [status, signals] = await Promise.all([api('/status'), api('/diagnostics')]);
    if (read !== diagnosticsRead || session !== csrf) return;
    const observed = status.archive?.last_received_at;
    const rows = [['Архив', status.archive?.state === 'ready' ? 'Доступен для чтения' : status.archive?.state === 'partial' ? 'Доступен частично; требуется проверка событий' : 'Недоступен'],
      ['Последнее сохранённое событие', observed ? new Date(observed).toLocaleString('ru-RU') : 'Неизвестно']];
    const titles = {collector: 'Порт сборщика', delivery: 'Доставка', tunnel: 'Туннель', webhook: 'Webhook'};
    const labels = {available: 'Доступен', unavailable: 'Недоступен', unknown: 'Неизвестно'};
    for (const [key, title] of Object.entries(titles)) rows.push([title, labels[signals[key]?.state] ?? labels.unknown]);
    const telegramRow = document.createElement('p');
    telegramRow.textContent = 'Telegram webhook — Неизвестно';
    section.replaceChildren(...rows.map(([title, value]) => {
      const item = document.createElement('p');
      item.textContent = title + ' — ' + value;
      return item;
    }));
    const note = document.createElement('p');
    note.textContent = 'Состояние очереди и порта не подтверждает доставку или полноту ленты.';
    section.append(telegramRow, note);
    // Telegram is an optional signal: a failed or stalled request must not hide the archive and port.
    api('/telegram-health').then(telegram => {
      if (read !== diagnosticsRead || session !== csrf) return;
      const telegramLabels = {not_configured: 'Проверка не настроена', unknown: 'Неизвестно', webhook_not_set: 'Webhook не настроен', queued: 'Есть очередь', past_error: 'Ранее была ошибка', empty_queue: 'Очередь пуста'};
      const details = [telegramLabels[telegram.state]];
      if (telegram.pending_update_count !== null) details.push('ожидают: ' + telegram.pending_update_count);
      if (telegram.last_error_at) details.push('последняя ошибка: ' + new Date(telegram.last_error_at).toLocaleString('ru-RU'));
      if (telegram.observed_at) details.push('проверено: ' + new Date(telegram.observed_at).toLocaleString('ru-RU'));
      telegramRow.textContent = 'Telegram webhook — ' + details.join('; ');
      if (telegram.state === 'unknown' && !telegram.observed_at) {
        setTimeout(() => {
          if (read === diagnosticsRead && session === csrf && byId('diagnostics').open) refreshDiagnostics();
        }, 4000);
      }
    }).catch(() => {});
  } catch (error) {
    if (read === diagnosticsRead && session === csrf) section.textContent = error.message;
  }
}
byId('diagnostics').addEventListener('toggle', event => {
  if (event.target.open && csrf) refreshDiagnostics();
});
byId('refresh-diagnostics').addEventListener('click', refreshDiagnostics);

window.addEventListener('popstate', () => {
  if (!csrf) return;
  if (!confirmLeave(location.pathname.match(routePattern)?.[2] || null)) { history.pushState(null, '', shownPath); return; }
  openRoute().catch(notify);
});
// A reload or a closed tab loses unsaved edits of every task of this page: the browser asks first.
window.addEventListener('beforeunload', event => {
  if (csrf && editor.hasUnsaved({all: true})) { event.preventDefault(); event.returnValue = ''; }
});
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'visible' && csrf) { feed.refresh().catch(notify); refreshCollector(); }
});

editor.element.hidden = true;
try {
  const session = await api('/session');
  if (session.authenticated) await enter(session);
  else showSignIn();
} catch (error) {
  showSignIn();
  notify(error);
}
