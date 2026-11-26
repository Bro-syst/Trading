import {checkRates} from './rates.mjs';
/* Chat and message selection for the local review application. */
const element = (tag, className, text) => {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
};

const action = (label, handler, className = '') => {
  const button = element('button', className, label);
  button.type = 'button';
  button.addEventListener('click', handler);
  return button;
};

function textField(label, placeholder = '') {
  const wrap = element('label', 'field');
  wrap.append(element('span', '', label));
  const input = element('input');
  input.placeholder = placeholder;
  wrap.append(input);
  return {wrap, input};
}

function formatTime(value) {
  if (!value) return 'Время неизвестно';
  const date = new Date(value);
  return Number.isNaN(date.valueOf()) ? value : date.toLocaleString('ru-RU', {dateStyle: 'short', timeStyle: 'short'});
}

// Days are local calendar days of the browser, written as YYYY-MM-DD.
const pad = value => String(value).padStart(2, '0');
const localDay = (date = new Date()) => `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
const shiftDay = (day, delta) => {
  const [year, month, date] = day.split('-').map(Number);
  return new Date(Date.UTC(year, month - 1, date + delta)).toISOString().slice(0, 10);
};
const messageDay = message => {
  if (!message.sent_at) return '';
  const date = new Date(message.sent_at);
  return Number.isNaN(date.valueOf()) ? '' : localDay(date);
};
const formatDay = day => day.split('-').reverse().join('.');

function messageStatus(message) {
  const state = message.version_state || {};
  if (state.archive_state !== 'available' || !['processed', 'unprocessed'].includes(state.disposition) || !['idle', 'in_progress', 'needs_reconciliation'].includes(state.work_state)) return 'Состояние неизвестно';
  if (state.work_state === 'needs_reconciliation') return 'Нужна сверка';
  if (state.work_state === 'in_progress') return 'В работе';
  if (state.disposition_basis === 'manual') return 'Обработано вручную';
  if (state.disposition_basis === 'not_offer') return 'Не относится к заявкам';
  if (state.disposition_basis === 'resolved_positions') return 'Обработано';
  return 'Не обработано';
}

const statusTones = {
  'Обработано': 'ok', 'Обработано вручную': 'ok', 'В работе': 'work', 'Не обработано': 'idle',
  'Не относится к заявкам': 'muted', 'Нужна сверка': 'warn', 'Состояние неизвестно': 'warn',
  'Состояние не подтверждено': 'warn',
};

// Missing or unreadable times are shown rather than hidden: no information may be lost silently.
function receiptDiffers(message) {
  if (!message.received_at) return false;
  if (!message.sent_at) return true;
  const sent = new Date(message.sent_at).valueOf(), received = new Date(message.received_at).valueOf();
  return Number.isNaN(sent) || Number.isNaN(received) || Math.abs(received - sent) > 60000;
}

function rateDifference(source, final) {
  const parse = value => {
    const match = value.trim().replace(',', '.').match(/^(0|[1-9][0-9]{0,6})(?:\.([0-9]{1,6}))?$/);
    return match ? BigInt(match[1]) * 1000000n + BigInt((match[2] || '').padEnd(6, '0')) : null;
  };
  const a = parse(source), b = parse(final);
  if (a === null || b === null) return null;
  const diff = b - a;
  const magnitude = diff < 0n ? -diff : diff;
  const fractional = String(magnitude % 1000000n).padStart(6, '0').replace(/0+$/, '');
  return (diff < 0n ? '-' : '') + String(magnitude / 1000000n) + (fractional ? '.' + fractional : '');
}

export function createFeed({api, onTask, notify, onNavigate = () => {}, initialDay = 'today', now = () => new Date()}) {
  const root = element('div', 'feed-root');
  const archiveNotice = element('p', 'warning archive-warning');
  archiveNotice.hidden = true;
  const dayBar = element('div', 'day-bar');
  const layout = element('div', 'feed-layout');
  const sidebar = element('aside', 'chat-sidebar');
  const panel = element('section', 'feed-panel');
  layout.append(sidebar, panel);
  root.append(archiveNotice, dayBar, layout);
  const state = {
    archiveProblems: [], chats: [], messages: [], tasks: [], tasksCursor: null, active: null, filter: 'all', nextCursor: null,
    selectedMessages: new Set(), selectedFiles: new Set(), mappingOpen: false,
    mappingOptions: [], mappingCursor: null, mappingTarget: '', mappingReason: '', mappingHistory: null, memberships: new Map(), busy: false,
    fresh: false, refreshing: false, overlap: [], kind: '', sourceRate: '', finalRate: '', markup: '', instruction: '',
    // The shared day follows the current date until the operator picks another one.
    global: initialDay === 'all' ? {mode: 'all'} : {mode: 'today'}, overrides: new Map(),
    settingsOpen: false, loadedKey: null, loadedFilter: null, updatedAt: null, mappingError: '',
  };
  // A background refresh rebuilds the panel; never do it under the operator's hands.
  const editing = () => {
    const active = document.activeElement;
    return Boolean(active && root.contains?.(active) && ['INPUT', 'SELECT', 'TEXTAREA'].includes(active.tagName));
  };
  const effective = (chatId = state.active) => {
    const own = chatId ? state.overrides.get(chatId) : null;
    const source = own || state.global;
    const scope = own ? 'chat' : 'global';
    if (source.mode === 'all') return {mode: 'all', scope};
    return {mode: 'day', day: source.mode === 'today' ? localDay(now()) : source.day, scope};
  };
  const filterKey = filter => filter.mode === 'all' ? 'all' : filter.day;
  // The server filters by UTC date, so ask for the neighbouring days too and
  // narrow to the local day in the browser.
  const messagesQuery = (filter, cursor) => {
    const params = new URLSearchParams();
    if (filter.mode === 'day') { params.set('from', shiftDay(filter.day, -1)); params.set('to', shiftDay(filter.day, 1)); }
    if (cursor) params.set('cursor', cursor);
    const text = params.toString();
    return text ? '?' + text : '';
  };
  let automaticFinal = false;
  const pending = new Map();
  const orderReasons = new Map();
  let generation = 0;
  let timer = null;
  const invalidate = () => { generation++; state.fresh = false; };
  const stop = () => { invalidate(); if (timer) clearInterval(timer); timer = null; render(); };
  const start = () => {
    if (!timer) {
      timer = setInterval(() => {
        if (document.visibilityState !== 'hidden' && !state.refreshing && !editing()) refresh({quiet: true}).catch(safeNotify);
      }, 15000);
      timer.unref?.();
    }
  };
  const save = async (path, body) => {
    const fingerprint = JSON.stringify([path, body]);
    if (!pending.has(fingerprint)) pending.set(fingerprint, crypto.randomUUID());
    let result;
    try { result = await api(path, {method: 'POST', body, key: pending.get(fingerprint)}); }
    catch (error) { if (error?.status >= 400 && error?.status < 500) pending.delete(fingerprint); throw error; }
    return {result, done: () => pending.delete(fingerprint)};
  };
  const safeNotify = (error) => notify(error?.message || 'Не удалось выполнить действие. Повторите попытку.');
  const selected = () => state.messages.filter(message => state.selectedMessages.has(message.source_version_id));
  const activeChat = () => state.chats.find(chat => chat.id === state.active);
  const selectMessage = (message, enabled) => {
    if (enabled) state.selectedMessages.add(message.source_version_id);
    else state.selectedMessages.delete(message.source_version_id);
    render();
  };
  const selectFile = (file, enabled) => {
    if (enabled && !state.selectedFiles.has(file.version_id) && state.selectedFiles.size >= 20) {
      notify('Можно выбрать не более 20 файлов. Снимите отметку с другого файла.');
      render();
      return;
    }
    if (enabled) state.selectedFiles.add(file.version_id);
    else state.selectedFiles.delete(file.version_id);
    render();
  };
  const run = async (fn) => {
    if (state.busy) return;
    state.busy = true;
    try { await fn(); } catch (error) {
      if (error?.status === 409) {
        try { await refresh(); } catch { invalidate(); render(); }
      }
      safeNotify(error);
    }
    finally { state.busy = false; }
  };
  const setPages = (messages, cursor) => {
    const latest = new Map();
    const proven = new Set();
    const groups = new Map();
    for (const message of messages) {
      if (!groups.has(message.id)) groups.set(message.id, []);
      groups.get(message.id).push(message);
    }
    for (const message of messages) latest.set(message.id, message.source_version_id);
    for (const [id, versions] of groups) {
      const explicit = versions.some(message => typeof message.is_current === 'boolean');
      const current = versions.filter(message => message.is_current === true);
      if (versions.some(message => (message.problems || []).includes('source_order_ambiguous')) || (explicit && current.length !== 1)) latest.delete(id);
      else if (explicit) {
        latest.set(id, current[0].source_version_id);
        proven.add(id);
      }
    }
    // A message's versions can span pages. Until the next page is read,
    // never claim that the final visible message version is current.
    const boundary = cursor && messages.length ? messages[messages.length - 1].id : null;
    state.messages = messages.map(message => ({
      ...message, isCurrentVersion: latest.get(message.id) === message.source_version_id &&
        (message.id !== boundary || proven.has(message.id)),
      versionBoundary: message.id === boundary,
    }));
    state.nextCursor = cursor;
  };
  // quiet: the periodic refresh keeps showing the last data instead of flashing
  // "state unknown" every time; a failed read still marks the data unconfirmed.
  const refresh = async ({quiet = false} = {}) => {
    const read = ++generation;
    const chatId = state.active;
    state.refreshing = true;
    if (!quiet) { state.fresh = false; render(); }
    try {
    const chats = await api('/chats?refresh=force');
    if (read !== generation || chatId !== state.active) return;
    state.chats = chats.items || [];
    state.archiveProblems = Array.isArray(chats.archive_problems) ? chats.archive_problems : [];
    if (state.active && !state.chats.some(chat => chat.id === state.active)) {
      state.active = null;
      state.messages = [];
      state.tasks = [];
      state.nextCursor = null;
    }
    if (state.active) {
      const filter = effective();
      const key = state.active + '|' + filterKey(filter);
      if (state.loadedKey !== key) {
        // Another day or chat: the old selection no longer matches the visible feed.
        const dropped = state.selectedMessages.size + state.selectedFiles.size;
        state.messages = []; state.nextCursor = null; state.overlap = [];
        state.selectedMessages.clear(); state.selectedFiles.clear(); state.memberships.clear();
        if (dropped) notify('Выбор сброшен: изменился день ленты.');
      }
      const count = state.messages.length;
      const path = `/chats/${encodeURIComponent(state.active)}/messages`;
      const [first, tasks] = await Promise.all([api(path + messagesQuery(filter)), api(`/chats/${encodeURIComponent(state.active)}/tasks`)]);
      const items = [...(first.items || [])];
      let cursor = first.next_cursor || null;
      while (cursor && items.length < count) {
        const page = await api(path + messagesQuery(filter, cursor));
        items.push(...(page.items || []));
        cursor = page.next_cursor || null;
      }
      if (read !== generation || chatId !== state.active) return;
      state.loadedKey = key; state.loadedFilter = filter;
      setPages(items, cursor);
      state.tasks = tasks.items || [];
      state.tasksCursor = tasks.next_cursor || null;
    }
    state.fresh = true;
    state.updatedAt = now();
    } catch (error) {
      if (read === generation) state.fresh = false;
      throw error;
    } finally {
      if (read === generation) { state.refreshing = false; render(); }
    }
  };
  const more = () => run(async () => {
    if (!state.nextCursor) return;
    const read = generation, chatId = state.active;
    const page = await api(`/chats/${encodeURIComponent(chatId)}/messages` + messagesQuery(state.loadedFilter || effective(chatId), state.nextCursor));
    if (read !== generation || chatId !== state.active) return;
    setPages([...state.messages, ...(page.items || [])], page.next_cursor || null);
    render();
  });
  const navigate = async (id) => {
    invalidate();
    state.active = id;
    state.messages = [];
    state.nextCursor = null;
    state.selectedMessages.clear();
    state.selectedFiles.clear();
    state.mappingOpen = false;
    state.mappingHistory = null;
    state.mappingReason = ''; state.mappingTarget = ''; state.mappingError = '';
    state.memberships.clear();
    await refresh();
  };
  const canMark = (rows, type) => rows.length > 0 && rows.every(row => {
    const version = row.version_state || {};
    if (!state.fresh || !row.isCurrentVersion || version.archive_state !== 'available') return false;
    if (type === 'reopen') return Boolean(version.manual_mark);
    return ['processed', 'unprocessed'].includes(version.disposition) && version.work_state === 'idle';
  });
  const mark = (type) => run(async () => {
    const rows = selected();
    if (!canMark(rows, type)) return notify('Проверьте состояние выбранных сообщений и обновите ленту.');
    const items = rows.map(row => ({message_id: row.id, expected_source_version_id: row.source_version_id}));
    const op = await save(`/chats/${encodeURIComponent(state.active)}/messages/disposition`,
      {action: type, messages: items, reason: null});
    op.done();
    state.selectedMessages.clear();
    await refresh();
    notify(type === 'reopen' ? 'Ручные отметки сняты.' : 'Отметки сохранены.');
  });

  const makeTask = () => run(async () => {
    const textVersions = [...state.selectedMessages];
    const chosenFiles = new Set(state.selectedFiles);
    const withFiles = state.messages.filter(message =>
      (message.attachments || []).some(file => chosenFiles.has(file.version_id)));
    const versions = [...new Set([...textVersions, ...withFiles.map(message => message.source_version_id)])];
    if (!state.fresh) return notify('Актуальность ленты не подтверждена. Обновите её.');
    if (state.overlap.length) return notify('Сначала проверьте разрешение пересечения задач.');
    if (!versions.length) return notify('Выберите сообщения или файлы для разбора.');
    if ([...chosenFiles].some(id => !state.messages.some(message => message.isCurrentVersion &&
      (message.attachments || []).some(file => file.version_id === id && file.received === 'saved')))) {
      return notify('Выбранный файл больше недоступен или его версия изменилась. Проверьте выбор.');
    }
    if (versions.some(id => !state.messages.find(message => message.source_version_id === id)?.isCurrentVersion)) {
      return notify('Выбрана устаревшая версия. Снимите отметку и выберите актуальное сообщение.');
    }
    const rates = checkRates(state.sourceRate, state.markup, state.finalRate);
    if (rates.message) return notify(rates.message);
    const normalized = value => value.trim() ? value.trim().replace(',', '.') : null;
    const body = {
      chat_id: state.active, title: null, message_versions: versions, file_versions: [...chosenFiles],
      instruction_scope: {kind: 'selected_sources', source_version_ids: versions, position_ids: []},
      kind: state.kind || null, source_rate: normalized(state.sourceRate), final_rate: normalized(state.finalRate),
      markup_pp: normalized(state.markup), instruction: state.instruction.trim() || null,
    };
    const taskFingerprint = JSON.stringify(['/tasks', body]);
    if ([...pending.keys()].some(key => key.startsWith('["/tasks",') && key !== taskFingerprint)) {
      return notify('Исход предыдущего создания неизвестен. Верните прежний выбор и повторите с прежним ключом или выполните сверку.');
    }
    let op;
    try { op = await save('/tasks', body); } catch (error) {
      if (error?.status === 409 && error?.code === 'overlap' && Array.isArray(error.fields?.conflicting_task_ids)) {
        pending.delete(JSON.stringify(['/tasks', body]));
        state.overlap = error.fields.conflicting_task_ids;
        render();
        return;
      }
      throw error;
    }
    state.overlap = [];
    const materials = state.messages.filter(message => versions.includes(message.source_version_id));
    await onTask(op.result.task, materials);
    op.done();
    await refresh();
  });

  function renderChats() {
    sidebar.replaceChildren();
    sidebar.append(element('h2', 'section-title', 'Чаты'));
    if (!state.chats.length) {
      sidebar.append(element('p', 'empty', 'В архиве пока нет сообщений.'));
      return;
    }
    for (const chat of state.chats) {
      const item = action('', () => run(async () => { onNavigate(chat.id); await navigate(chat.id); }), 'chat-item');
      if (state.active === chat.id) item.classList.add('active');
      item.append(element('strong', 'chat-name', chat.name || 'Без названия'));
      item.append(element('span', 'chat-id', chat.source === 'whatsapp' ? 'WhatsApp · ID ' + chat.source_chat_id : chat.telegram_chat_id ? 'ID ' + chat.telegram_chat_id : ''));
      const own = state.overrides.get(chat.id);
      if (own) item.append(element('span', 'chat-count', 'Свой день: ' + (own.mode === 'all' ? 'все дни' : formatDay(own.day))));
      const count = element('span', 'chat-count');
      count.textContent = `Необработано ${state.fresh ? (chat.unanalysed ?? 'неизвестно') : 'неизвестно'} · Вопросы ${chat.questions ?? 'неизвестно'}`;
      item.append(count);
      item.append(element('span', 'chat-count', `Непросмотрено ${state.fresh ? (chat.unseen ?? 'неизвестно') : 'неизвестно'} · Готово ${state.fresh ? (chat.ready_positions ?? 'неизвестно') : 'неизвестно'}`));
      if (chat.last_received_at) item.append(element('time', 'chat-time', formatTime(chat.last_received_at)));
      sidebar.append(item);
    }
  }

  const reload = () => { render(); refresh().catch(safeNotify); };
  const setGlobal = value => { state.global = value; reload(); };
  const setOverride = (chatId, value) => {
    if (value) state.overrides.set(chatId, value); else state.overrides.delete(chatId);
    reload();
  };
  const describeDay = filter => filter.mode === 'all' ? 'все дни' : formatDay(filter.day);

  function renderDayBar() {
    dayBar.replaceChildren();
    const today = localDay(now());
    dayBar.append(element('strong', 'day-title', 'День'));
    const field = element('input');
    field.type = 'date';
    field.value = state.global.mode === 'day' ? state.global.day : today;
    field.setAttribute('aria-label', 'День для всех чатов');
    field.addEventListener('change', () => {
      // Today stays "automatic" so the feed moves on at midnight.
      setGlobal(field.value && field.value !== today ? {mode: 'day', day: field.value} : {mode: 'today'});
    });
    dayBar.append(field);
    const todayButton = action('Сегодня', () => setGlobal({mode: 'today'}), 'filter-button');
    todayButton.classList.toggle('active', state.global.mode === 'today');
    const allButton = action('Все дни', () => setGlobal({mode: 'all'}), 'filter-button');
    allButton.classList.toggle('active', state.global.mode === 'all');
    dayBar.append(todayButton, allButton);
    const own = state.overrides.size;
    dayBar.append(element('span', 'muted', 'Для всех чатов · местное время' +
      (own ? ` · свой день в чатах: ${own}` : '')));
  }

  function renderChatSettings(chat) {
    const filter = effective(chat.id);
    const own = state.overrides.get(chat.id);
    const globalFilter = effective(null);
    const box = element('details', 'chat-settings');
    box.append(element('summary', '', `Настройки чата · ${describeDay(filter)}${own ? ' (свой день)' : ''}`));
    box.open = state.settingsOpen;
    box.addEventListener('toggle', () => { state.settingsOpen = box.open; });
    const label = element('label', 'field');
    label.append(element('span', '', 'День ленты этого чата'));
    const select = element('select');
    for (const [value, text] of [['inherit', `Как в общем фильтре (${describeDay(globalFilter)})`], ['day', 'Свой день'], ['all', 'Все дни']]) {
      const option = element('option', '', text);
      option.value = value;
      select.append(option);
    }
    select.value = own ? own.mode : 'inherit';
    select.addEventListener('change', () => {
      if (select.value === 'inherit') setOverride(chat.id, null);
      else if (select.value === 'all') setOverride(chat.id, {mode: 'all'});
      else setOverride(chat.id, {mode: 'day', day: own?.day || globalFilter.day || localDay(now())});
    });
    label.append(select);
    box.append(label);
    if (own?.mode === 'day') {
      const dayField = element('label', 'field');
      dayField.append(element('span', '', 'Дата'));
      const input = element('input');
      input.type = 'date';
      input.value = own.day;
      input.addEventListener('change', () => { if (input.value) setOverride(chat.id, {mode: 'day', day: input.value}); });
      dayField.append(input);
      box.append(dayField);
    }
    box.append(element('p', 'muted', 'Настройка действует только в этом окне и сбрасывается при перезагрузке страницы.'));
    return box;
  }

  function renderMapping(chat) {
    const box = element('div', 'mapping-box');
    if (chat.pending_mapping) {
      const pendingMapping = chat.pending_mapping;
      box.append(element('p', 'warning', pendingMapping.restore ? 'После восстановления копии требуется сверить привязку с сервером.' : 'Предыдущая привязка требует сверки. Повтор использует сохранённый запрос.'));
      box.append(action('Проверить привязку', () => run(async () => {
        if (pendingMapping.restore) await api('/mappings/reconcile-restore', {method:'POST', body:{key:pendingMapping.key}});
        else await api('/mappings', {method:'POST', body:pendingMapping.body, key:pendingMapping.key});
        state.mappingOpen = false;
        await refresh();
        notify(pendingMapping.restore ? 'Привязка сверена. После сверки остальных данных завершите восстановление.' : 'Привязка сохранена и сверена.');
      }), 'button-secondary'));
      return box;
    }
    const summary = chat.mapping
      ? `Чат приложения: ${chat.mapping.target_name} · ${chat.mapping.target_chat_id}`
      : 'Чат приложения не выбран';
    box.append(element('span', 'mapping-summary', summary));
    box.append(action(state.mappingHistory ? 'Скрыть историю' : 'История привязки', () => run(async () => {
      if (state.mappingHistory) { state.mappingHistory = null; render(); return; }
      const result = await api('/mappings/history');
      state.mappingHistory = {items: (result.items || []).filter(item => item.archive_chat_id === chat.id),
        nextCursor: result.next_cursor};
      render();
    }), 'button-secondary'));
    if (state.mappingHistory) {
      const list = element('div', 'mapping-history');
      if (!state.mappingHistory.items.length && !state.mappingHistory.nextCursor) list.append(element('p', '', 'Записей истории нет.'));
      for (const item of state.mappingHistory.items) {
        const before = item.previous?.mapping;
        const after = item.current?.mapping;
        list.append(element('p', '', [formatTime(item.occurred_at), item.action,
          before ? `${before.target_name} · ${before.target_chat_id}` : 'Без привязки',
          after ? `${after.target_name} · ${after.target_chat_id}` : 'Без привязки',
          item.reason || 'Причина не указана'].join(' · ')));
        for (const [label, snapshot] of [['Прежний контекст', item.previous], ['Новый контекст', item.current]]) {
          if (snapshot) list.append(element('p', 'muted',
            `${label}: ${snapshot.target_platform || 'неизвестная платформа'} · ${snapshot.target_instance_ref || 'экземпляр неизвестен'}`));
        }
      }
      if (state.mappingHistory.nextCursor) {
        list.append(element('p', 'warning', 'Показана неполная история.'));
        list.append(action('Показать ещё историю', () => run(async () => {
          let result;
          try { result = await api('/mappings/history?cursor=' + encodeURIComponent(state.mappingHistory.nextCursor)); }
          catch (error) {
            if ([409, 410].includes(error?.status)) {
              state.mappingHistory = null; render();
              return notify('Срок страницы истории истёк. Откройте историю заново.');
            }
            throw error;
          }
          if (state.active !== chat.id || !state.mappingHistory) return;
          state.mappingHistory.items.push(...(result.items || []).filter(item => item.archive_chat_id === chat.id));
          state.mappingHistory.nextCursor = result.next_cursor || null;
          render();
        }), 'button-secondary'));
      }
      box.append(list);
    }
    // The form opens even when the list cannot be read, so the reason is visible next to the button.
    const loadTargets = async () => {
      state.mappingError = '';
      try {
        const result = await api('/target-chats');
        state.mappingOptions = result.items || [];
        state.mappingCursor = result.next_cursor || null;
      } catch (error) {
        state.mappingOptions = []; state.mappingCursor = null;
        state.mappingError = error?.message || 'Не удалось загрузить чаты приложения.';
      }
    };
    box.append(action(state.mappingOpen ? 'Отмена' : chat.mapping ? 'Изменить' : 'Привязать', () => run(async () => {
      if (state.mappingOpen) { state.mappingOpen = false; state.mappingError = ''; render(); return; }
      await loadTargets();
      state.mappingOpen = true;
      state.mappingTarget = '';
      render();
    }), 'button-secondary'));
    if (!state.mappingOpen) return box;
    if (state.mappingError) {
      box.append(element('p', 'warning', state.mappingError));
      box.append(action('Повторить загрузку', () => run(async () => { await loadTargets(); render(); }), 'button-secondary'));
    } else if (!state.mappingOptions.length) {
      box.append(element('p', 'warning', 'На сервере нет чатов для привязки. Создайте чат на сервере или проверьте подключение.'));
    }
    const select = element('select');
    select.setAttribute('aria-label', 'Чат приложения');
    const initial = element('option', '', 'Выберите чат приложения');
    initial.value = '';
    select.append(initial);
    for (const option of state.mappingOptions) {
      const row = element('option', '', `${option.name} · ${option.platform} · ${option.id}`);
      row.value = String(option.id);
      select.append(row);
    }
    select.value = state.mappingTarget;
    const reason = textField('Причина выбора', 'Например: основной чат этого источника');
    reason.input.value = state.mappingReason;
    let saveMapping;
    // Save stays disabled until both fields are filled; the click handler checks again.
    const sync = () => { if (saveMapping) saveMapping.disabled = !(select.value && reason.input.value.trim()); };
    select.addEventListener('change', () => { state.mappingTarget = select.value; sync(); });
    reason.input.addEventListener('input', () => { state.mappingReason = reason.input.value; sync(); });
    saveMapping = action('Сохранить привязку', () => run(async () => {
      if (!select.value || !reason.input.value.trim()) return notify('Выберите чат и укажите причину.');
      const op = await save('/mappings', {archive_chat_id: chat.id, target_chat_id: Number(select.value),
        expected_revision: chat.mapping?.revision || null, reason: reason.input.value.trim()});
      op.done();
      state.mappingOpen = false;
      state.mappingReason = '';
      state.mappingTarget = '';
      state.mappingHistory = null;
      await refresh();
      notify('Привязка сохранена.');
    }), 'button-primary');
    if (state.mappingOptions.length) box.append(select);
    if (state.mappingCursor) box.append(action('Показать ещё чаты', () => run(async () => {
      const result = await api('/target-chats?cursor=' + encodeURIComponent(state.mappingCursor));
      state.mappingOptions.push(...(result.items || []));
      state.mappingCursor = result.next_cursor || null;
      render();
    }), 'button-secondary'));
    box.append(reason.wrap, saveMapping);
    if (state.mappingOptions.length) box.append(element('p', 'muted', 'Выберите чат и укажите причину: без этого привязку сохранить нельзя.'));
    sync();
    return box;
  }

  function renderMessage(message) {
    const article = element('article', 'message-card');
    article.dataset.sourceVersion = message.source_version_id;
    const head = element('div', 'message-heading');
    const selection = element('label', 'checkbox-label');
    const check = element('input');
    check.type = 'checkbox';
    check.checked = state.selectedMessages.has(message.source_version_id);
    check.disabled = !message.isCurrentVersion && !check.checked;
    check.setAttribute('aria-label', 'Выбрать сообщение');
    check.addEventListener('change', () => selectMessage(message, check.checked));
    selection.append(check, element('strong', '', message.author || 'Автор неизвестен'));
    head.append(selection, element('time', 'message-time', formatTime(message.sent_at)));
    const statusText = state.fresh ? messageStatus(message) : 'Состояние не подтверждено';
    const badge = element('span', 'status', statusText);
    badge.dataset.tone = statusTones[statusText] || 'warn';
    // Status badge and small notes share one row; the dots between notes come from CSS.
    const info = element('div', 'message-info');
    info.append(badge, element('small', 'message-meta',
      message.version_state?.view === 'viewed' ? 'Просмотрено' :
        message.version_state?.view === 'unknown' ? 'Просмотр неизвестен' : 'Не просмотрено'));
    // The receipt time repeats the sending time for ordinary messages; show it only when it adds information.
    if (receiptDiffers(message)) info.append(element('small', 'message-meta', `Получено ${formatTime(message.received_at)}`));
    if (message.direction && message.direction !== 'unknown') info.append(element('small', 'message-meta', message.direction === 'incoming' ? 'Входящее' : 'Исходящее'));
    if (message.is_edited) info.append(element('small', 'message-meta', 'Отредактировано' + (message.edited_at ? ` ${formatTime(message.edited_at)}` : '')));
    article.append(head, info);
    if ((message.problems || []).includes('archive_event_unreadable')) article.append(element('small', 'warning', 'Часть событий архива повреждена или недоступна. Их влияние неизвестно; обработка заблокирована.'));
    if ((message.problems || []).includes('sent_at_unknown')) article.append(element('small', 'warning', 'Время исходного сообщения не подтверждено; обработка заблокирована.'));
    if ((message.problems || []).includes('source_order_ambiguous')) article.append(element('small', 'warning', 'Порядок версий не подтверждён. Выбор для обработки недоступен.'));
    if ((message.problems || []).includes('source_order_ambiguous') && message.order_candidate && message.order_fingerprint) {
      const reason = textField('Основание выбора этой версии');
      reason.input.value = orderReasons.get(message.source_version_id) || '';
      reason.input.maxLength = 500;
      reason.input.addEventListener('input', () => orderReasons.set(message.source_version_id, reason.input.value));
      const choose = action('Использовать эту версию', () => run(async () => {
        const value = (orderReasons.get(message.source_version_id) || '').trim();
        if (!value) return notify('Укажите короткое основание выбора.');
        const op = await save(`/chats/${encodeURIComponent(message.chat_id)}/messages/${encodeURIComponent(message.id)}/source-order`,
          {expected_fingerprint: message.order_fingerprint, source_version_id: message.source_version_id, reason: value});
        op.done();
        orderReasons.delete(message.source_version_id);
        await refresh();
        notify('Выбор версии сохранён. При изменении архива потребуется новая проверка.');
      }), 'button-secondary');
      choose.disabled = !state.fresh || message.versionBoundary;
      article.append(reason.wrap, choose);
    }
    if (message.versionBoundary) article.append(element('small', 'message-meta', 'Загрузите следующую страницу для проверки версии.'));
    else if (!message.isCurrentVersion && !(message.problems || []).includes('source_order_ambiguous')) article.append(element('small', 'message-meta', 'Другая версия сообщения'));
    if (message.text !== null && message.text !== undefined && message.text !== '') {
      article.append(element('p', 'message-text', message.text));
    } else {
      article.append(element('p', 'message-empty', 'Сообщение без текста'));
    }
    const relations = [];
    if (message.relations?.album_id) relations.push('Альбом');
    if (message.relations?.forward) relations.push('Пересланное сообщение');
    if (message.relations?.replies?.length) relations.push('Ответ на сообщение');
    if (relations.length) article.append(element('small', 'message-meta', relations.join(' · ')));
    for (const relation of message.local_relations || []) {
      const label = {reply: 'Ответ', external_reply: 'Внешний ответ', forward: 'Пересылка'}[relation.kind] || 'Связь';
      const detail = relation.state === 'resolved' ? 'цель доступна в архиве' : relation.state === 'ambiguous' ? 'цель неоднозначна' : 'цель недоступна';
      article.append(element('small', 'message-meta', `${label}: ${detail}`));
    }
    for (const file of message.attachments || []) {
      const fileRow = element('div', 'attachment');
      const wrap = element('label', 'checkbox-label');
      const checkbox = element('input');
      checkbox.type = 'checkbox';
      checkbox.checked = state.selectedFiles.has(file.version_id);
      checkbox.disabled = (file.received !== 'saved' || !message.isCurrentVersion) && !checkbox.checked;
      checkbox.setAttribute('aria-label', `Выбрать файл ${file.name || 'без названия'}`);
      checkbox.addEventListener('change', () => selectFile(file, checkbox.checked));
      wrap.append(checkbox, element('span', 'attachment-name', file.name || 'Файл'));
      fileRow.append(wrap);
      if (file.received === 'saved') {
        const link = element('a', 'attachment-open', 'Открыть');
        link.href = `/local/v1/files/${encodeURIComponent(file.id)}/preview?version_id=${encodeURIComponent(file.version_id)}`;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        fileRow.append(link);
      } else fileRow.append(element('span', 'status', file.received === 'pending' ? 'Ожидается' : 'Файл недоступен'));
      const uses = file.uses || [];
      if (uses.length) fileRow.append(element('small', '', uses.map(use => use.human_review === 'reviewed' ? 'Просмотрен' : 'Не просмотрен').join(' · ')));
      article.append(fileRow);
    }
    const markViewed = action('Отметить просмотренным', () => run(async () => {
      const op = await save(`/chats/${encodeURIComponent(message.chat_id)}/messages/${encodeURIComponent(message.id)}/view`,
        {expected_source_version_id: message.source_version_id});
      op.done();
      await refresh();
    }), 'button-text');
    markViewed.disabled = !state.fresh || !message.isCurrentVersion;
    article.append(markViewed);
    article.append(action(state.memberships.has(message.source_version_id) ? 'Скрыть задачи' : 'Задачи сообщения', () => run(async () => {
      if (state.memberships.has(message.source_version_id)) { state.memberships.delete(message.source_version_id); render(); return; }
      const path = `/chats/${encodeURIComponent(message.chat_id)}/messages/${encodeURIComponent(message.id)}/versions/${encodeURIComponent(message.source_version_id)}/tasks`;
      const response = await api(path);
      state.memberships.set(message.source_version_id, response);
      render();
    }), 'button-text'));
    const membership = state.memberships.get(message.source_version_id);
    if (membership) {
      const list = element('div', 'message-tasks');
      if (membership.archive_state === 'unknown') list.append(element('p', 'warning', 'Архив недоступен, текущая версия неизвестна.'));
      else if (!membership.items.length && !membership.next_cursor) list.append(element('p', '', 'Для этой версии задач не найдено.'));
      for (const task of membership.items) {
        list.append(action(`Задача · ${task.task_state}`, () => run(async () => {
          const response = await api(`/tasks/${encodeURIComponent(task.task_id)}`);
          await onTask(response.task, state.messages.filter(item => response.task.message_versions.includes(item.source_version_id)));
        }), 'button-text'));
      }
      if (membership.next_cursor) {
        list.append(element('p', 'warning', 'Показан неполный список задач.'));
        list.append(action('Показать ещё задачи сообщения', () => run(async () => {
          const path = `/chats/${encodeURIComponent(message.chat_id)}/messages/${encodeURIComponent(message.id)}/versions/${encodeURIComponent(message.source_version_id)}/tasks`;
          let page;
          try { page = await api(path + '?cursor=' + encodeURIComponent(membership.next_cursor)); }
          catch (error) {
            if ([409, 410].includes(error?.status)) {
              state.memberships.delete(message.source_version_id); render();
              return notify('Список задач изменился. Откройте его заново.');
            }
            throw error;
          }
          if (state.active !== message.chat_id || state.memberships.get(message.source_version_id) !== membership) return;
          membership.items.push(...(page.items || []));
          membership.next_cursor = page.next_cursor || null;
          membership.archive_state = page.archive_state;
          render();
        }), 'button-secondary'));
      }
      article.append(list);
    }
    return article;
  }

  function renderParameters() {
    const box = element('div', 'selection-panel');
    const summary = element('strong', 'selection-count',
      `Выбрано: ${state.selectedFiles.size} файлов · ${state.selectedMessages.size} сообщений`);
    box.append(summary);
    const buttons = element('div', 'action-row');
    const create = action('Разобрать', makeTask, 'button-primary');
    create.disabled = !state.fresh || state.overlap.length > 0 || !(state.selectedMessages.size || state.selectedFiles.size);
    if (!state.fresh) box.append(element('p', 'warning', 'Актуальность ленты не подтверждена. Обновите данные.'));
    if (state.nextCursor) box.append(element('p', 'warning', 'Загружена не вся лента; общий объём неизвестен.'));
    const chosen = state.messages.filter(message => state.selectedMessages.has(message.source_version_id) ||
      (message.attachments || []).some(file => state.selectedFiles.has(file.version_id)));
    if (chosen.length) box.append(element('p', 'muted', `Границы выбранного набора: ${formatTime(chosen[0].sent_at)} — ${formatTime(chosen[chosen.length - 1].sent_at)} · исходных сообщений ${chosen.length}`));
    if (state.overlap.length) {
      box.append(element('p', 'warning', 'Выбранные сообщения уже входят в другие задачи. Откройте их и разрешите пересечение перед новой попыткой.'));
      box.append(action('Проверить разрешение пересечения', () => run(async () => {
        const results = await Promise.all(state.overlap.map(id => api(`/tasks/${encodeURIComponent(id)}`)));
        if (results.every(result => ['deferred', 'completed'].includes(result.task?.state))) {
          state.overlap = [];
          await refresh();
          notify('Пересечение разрешено. Можно создать новую задачу.');
        } else notify('Пересечение сохраняется. Отложите или завершите указанные задачи.');
      }), 'button-secondary'));
      for (const id of state.overlap) box.append(action(`Отложить задачу ${id}`, () => run(async () => {
        const result = await api(`/tasks/${encodeURIComponent(id)}`);
        const op = await save(`/tasks/${encodeURIComponent(id)}/disposition`, {expected_revision:result.task.revision,position_ids:[],messages:[],action:'defer',reason:null});
        op.done();
        state.overlap = state.overlap.filter(item => item !== id);
        await refresh();
        notify('Задача отложена.');
      }), 'button-secondary'));
      for (const id of state.overlap) box.append(action(`Открыть задачу ${id}`, () => run(async () => {
        const result = await api(`/tasks/${encodeURIComponent(id)}`);
        await onTask(result.task, state.messages.filter(message => result.task.message_versions.includes(message.source_version_id)));
      }), 'button-secondary'));
    }
    buttons.append(create);
    for (const [label, type] of [['Обработано', 'mark_processed'], ['Не относится к заявкам', 'not_offer'], ['Снять ручную отметку', 'reopen']]) {
      const button = action(label, () => mark(type), 'button-secondary');
      button.disabled = !canMark(selected(), type);
      buttons.append(button);
    }
    box.append(buttons);
    const params = element('div', 'parameters');
    const kindLabel = element('label', 'field');
    kindLabel.append(element('span', '', 'Тип'));
    const kind = element('select');
    for (const [value, label] of [['', 'Не определён'], ['company', 'Компания'], ['invoice', 'Счёт']]) {
      const option = element('option', '', label); option.value = value; kind.append(option);
    }
    kind.value = state.kind;
    kind.addEventListener('change', () => { state.kind = kind.value; });
    kindLabel.append(kind); params.append(kindLabel);
    const difference = element('p', 'rate-difference');
    const rateInputs = {};
    const updateRates = () => {
      let result = checkRates(state.sourceRate, state.markup, automaticFinal ? '' : state.finalRate);
      if ((automaticFinal || !state.finalRate.trim()) && result.calculated !== undefined) {
        state.finalRate = result.calculated; automaticFinal = true;
        rateInputs.finalRate.value = state.finalRate;
      } else if (automaticFinal && result.calculated === undefined) {
        state.finalRate = ''; rateInputs.finalRate.value = '';
      }
      result = checkRates(state.sourceRate, state.markup, state.finalRate);
      const value = rateDifference(state.sourceRate, state.finalRate);
      difference.textContent = result.message || (value === null ? '' : `Разница ставок ${value} п.п.`);
    };
    for (const [name, label] of [['sourceRate', 'Входящая ставка, %'], ['finalRate', 'Исходящая ставка, %'], ['markup', 'Наценка, п.п.']]) {
      const field = textField(label, 'Не указана');
      field.input.inputMode = 'decimal';
      field.input.value = state[name]; rateInputs[name] = field.input;
      field.input.addEventListener('input', () => { state[name] = field.input.value; if (name === 'finalRate') automaticFinal = false; updateRates(); });
      params.append(field.wrap);
    }
    const instruction = textField('Уточнение к задаче', 'Например, условия источника');
    instruction.input.value = state.instruction;
    instruction.input.addEventListener('input', () => { state.instruction = instruction.input.value; });
    params.append(instruction.wrap);
    updateRates();
    box.append(params, difference);
    return box;
  }

  function renderPanel() {
    panel.replaceChildren();
    const chat = activeChat();
    if (!chat) {
      panel.append(element('div', 'empty-state', 'Выберите чат, чтобы просмотреть сообщения.'));
      return;
    }
    const heading = element('div', 'feed-heading');
    const title = element('div');
    title.append(element('h2', '', chat.name || 'Чат без названия'));
    title.append(element('span', 'muted chat-id-label', chat.source === 'whatsapp' ? 'ID чата WhatsApp: ' + chat.source_chat_id : chat.telegram_chat_id ? 'ID чата Telegram: ' + chat.telegram_chat_id : ''));
    const reloadButton = action(state.refreshing && !state.fresh ? 'Обновление…' : 'Обновить', () => run(refresh), 'button-secondary');
    reloadButton.disabled = state.refreshing && !state.fresh;
    const updated = state.updatedAt && state.fresh ? element('span', 'muted updated-at', 'Обновлено ' + state.updatedAt.toLocaleTimeString('ru-RU')) : null;
    heading.append(title, ...(updated ? [updated] : []), reloadButton);
    panel.append(heading, renderMapping(chat), renderChatSettings(chat));

    if (state.tasks.length) {
      const section = element('section', 'task-list');
      section.append(element('h3', '', 'Задачи'));
      for (const task of state.tasks) {
        const taskButton = action(`${task.title || 'Задача'} · ${task.state}`, () => run(async () => {
          const result = await api(`/tasks/${encodeURIComponent(task.id)}`);
          await onTask(result.task, state.messages.filter(message =>
            result.task.message_versions.includes(message.source_version_id)));
        }), 'task-item');
        section.append(taskButton);
      }
      if (state.tasksCursor) section.append(action('Показать ещё задачи', () => run(async () => {
        const chatId = state.active, cursor = state.tasksCursor;
        let page;
        try { page = await api(`/chats/${encodeURIComponent(chatId)}/tasks?cursor=${encodeURIComponent(cursor)}`); }
        catch (error) {
          if ([409, 410].includes(error?.status)) { await refresh(); return notify('Список задач изменился. Начните просмотр заново.'); }
          throw error;
        }
        if (state.active !== chatId || state.tasksCursor !== cursor) return;
        state.tasks.push(...(page.items || [])); state.tasksCursor = page.next_cursor || null; render();
      }), 'button-secondary'));
      panel.append(section);
    }

    const tabs = element('div', 'filter-row');
    for (const [value, label] of [['all', 'Все'], ['unprocessed', 'Требуют обработки'], ['in_progress', 'В работе']]) {
      const tab = action(label, () => { state.filter = value; render(); }, 'filter-button');
      tab.classList.toggle('active', state.filter === value);
      tabs.append(tab);
    }
    panel.append(tabs);
    const dayFilter = effective();
    const list = element('div', 'messages');
    const matchesFilter = message => {
      const day = messageDay(message);
      if (dayFilter.mode === 'day' && day && day !== dayFilter.day) return false;
      if (state.filter === 'unprocessed') return message.version_state?.disposition !== 'processed';
      if (state.filter === 'in_progress') return ['in_progress', 'needs_reconciliation'].includes(message.version_state?.work_state);
      return true;
    };
    const groups = new Map();
    for (const message of state.messages) {
      if (!groups.has(message.id)) groups.set(message.id, []);
      groups.get(message.id).push(message);
    }
    let shown = 0;
    for (const versions of groups.values()) {
      const current = versions.find(message => message.isCurrentVersion);
      if (current ? !matchesFilter(current) : !versions.some(matchesFilter)) continue;
      shown += 1;
      if (versions.length === 1) { list.append(renderMessage(versions[0])); continue; }
      const group = element('div', 'message-versions');
      if (current) group.append(renderMessage(current));
      else {
        const ambiguous = versions.some(message => (message.problems || []).includes('source_order_ambiguous'));
        group.append(element('p', 'warning', ambiguous
          ? 'Порядок версий не подтверждён. Выбор для обработки недоступен.'
          : 'Актуальная версия пока недоступна.'));
      }
      const history = element('details');
      history.append(element('summary', '', current ? 'Другие версии' : 'Версии сообщения'));
      for (const version of versions) if (version !== current) history.append(renderMessage(version));
      group.append(history);
      list.append(group);
    }
    if (!shown) list.append(element('p', 'empty', dayFilter.mode === 'day' && !state.messages.length
      ? `За ${formatDay(dayFilter.day)} сообщений нет. Выберите другой день или «Все дни».`
      : 'Нет сообщений для выбранного фильтра.'));
    if (state.nextCursor) list.append(action('Показать ещё сообщения', more, 'button-secondary'));
    panel.append(list, renderParameters());
  }
  function render() {
    const damaged = state.archiveProblems.includes('archive_event_unreadable');
    archiveNotice.hidden = !damaged;
    archiveNotice.textContent = damaged ? 'Часть событий архива повреждена или недоступна. Их влияние неизвестно; обработка заблокирована.' : '';
    renderDayBar(); renderChats(); renderPanel();
  }
  render();
  return {element: root, stop, load: async (chatId) => {
    start();
    const next = chatId || null;
    if (next !== state.active) {
      invalidate();
      state.overlap = [];
      state.messages = [];
      state.nextCursor = null;
      state.selectedMessages.clear();
      state.selectedFiles.clear();
      state.mappingOpen = false;
      state.mappingHistory = null;
      state.mappingReason = ''; state.mappingTarget = ''; state.mappingError = '';
      state.memberships.clear();
    }
    state.active = next;
    await refresh();
  }, refresh, navigate};
}
