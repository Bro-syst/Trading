import {checkRates} from './rates.mjs';
/** Workspace for one task. All values returned by the service are rendered as text. */
import {renderCompanyData} from './company-details.mjs';
import {DELIVERY_VALUES, highlightParts, planPrefill, VAT_VALUES} from './prefill.mjs';
import {automaticBankDecision, bankNote} from './bank-check.mjs';
import {suggestGroups} from './groups.mjs';

// Receive or send a payment; a request without a choice receives one.
const REQUEST_TYPES = [['receive_payment', 'Получить оплату'], ['send_payment', 'Отправить оплату']];
const requestTypeOf = position => position.request_type === 'send_payment' ? 'send_payment' : 'receive_payment';

export function suggestSelection(identity, candidate) {
  const company = {};
  for (const field of ['inn', 'kpp', 'ogrn']) {
    if (identity[field] && candidate[field] && identity[field] !== candidate[field]) return {company:null, conflict:field, nameDiff:false};
  }
  for (const field of ['name', 'inn', 'kpp', 'ogrn']) {
    if (!identity[field] && candidate[field]) company[field] = candidate[field];
  }
  return {company, conflict:null, nameDiff:!!(identity.name && candidate.name && identity.name !== candidate.name)};
}

export function suggestSearchGuard() {
  let sequence = 0;
  return {invalidate: () => { sequence++; }, start: query => {
    const current = ++sequence;
    return value => current === sequence && query === value.trim();
  }};
}

// What the operator changed in a form, as opposed to what the model or the task parameters filled in.
const formKey = cache => JSON.stringify([cache.values, cache.groups, cache.kind, cache.requestType, cache.rateClears]);
const operatorEdited = cache => Boolean(cache?.dirty) && formKey(cache) !== cache.initial;

export function createEditor({ api, onPrepare, notify, onClose = null }) {
  const element = document.createElement('section');
  element.className = 'editor';
  element.setAttribute('aria-label', 'Заявки');
  let task = null;
  let detail = null;
  let materials = [];
  let chatMessages = [];
  let materialsComplete = false;
  let feedComplete = false;
  let active = null;
  let timer = null;
  let freshnessTimer = null;
  let generation = 0;
  let draftValues = new Map();
  let lastRun = null;
  // Why a failed run failed and what the model answered; read once per run from the local state.
  const failures = new Map();
  const loadFailure = runId => {
    if (failures.has(runId)) return;
    failures.set(runId, null);
    api(path() + '/analysis-failure/' + encodeURIComponent(runId), {validate: false})
      .then(result => { if (result?.failure) { failures.set(runId, result.failure); render(); } })
      .catch(() => {});
  };
  let ocrSnapshotKnown = true;
  let dialogueDraft = '';
  let sourceSelection = new Map();
  let productGroups = null;
  let productGroupWords = {};
  // Positions where the operator has already decided about groups; null while the history is unknown.
  let groupDecided = null;
  let priorReasons = new Map();
  let priorCriteria = new Map();
  let priorEpoch = 0;
  let acceptedClaims = new Map();
  let dialoguePositions = null;
  let dialogueQuestions = new Set();
  let refreshPromise = null;
  let prepareAction = null;
  // Saves the open form; set while a form is on screen so that "prepare" can save first.
  let saveForm = null;
  // Positions whose form was saved fold into a short summary until the operator asks to edit again.
  const formClosed = new Set();
  // Refreshes the "required fields" note in the footer while the operator types.
  let footerSync = null;
  // The full-screen window opens by itself once recognised drafts exist; the operator can fold it away.
  let fullScreen = true;
  const taskStates = new Map();
  const pending = new Map();

  const el = (name, text, cls) => {
    const node = document.createElement(name);
    if (text != null) node.textContent = String(text);
    if (cls) node.className = cls;
    return node;
  };
  // A square icon button: the icon is drawn by the style sheet, the label stays as text for screen readers, the hint explains the effect.
  const iconButton = (label, icon, hint, run) => {
    const node = button(label, run, `icon-btn icon-${icon}`);
    node.title = hint; node.setAttribute('aria-label', label);
    return node;
  };
  const button = (text, run, cls = '') => {
    const node = el('button', text, cls);
    node.type = 'button';
    node.addEventListener('click', async () => {
      if (node.disabled) return;
      node.disabled = true;
      try { await run(); } catch (error) { notify(error); }
      finally { if (node.isConnected) node.disabled = false; }
    });
    return node;
  };
  const submit = async (path, body, method = 'POST') => {
    const fingerprint = JSON.stringify([method, path, body]);
    if (!pending.has(fingerprint)) pending.set(fingerprint, crypto.randomUUID());
    generation += 1;
    refreshPromise = null;
    const response = await api(path, { method, body, key: pending.get(fingerprint) });
    pending.delete(fingerprint);
    return response;
  };
  const path = () => '/tasks/' + encodeURIComponent(task.id);
  const positionPath = p => path() + '/drafts/' + encodeURIComponent(p.position_id);
  const readDetail = async () => {
    const requestedTask = task.id;
    const requestedGeneration = generation;
    let result = await api(path());
    let matchingRun = null;
    let known = !result.task.run_id;
    if (result.task.run_id) {
      for (let attempt = 0; attempt < 3; attempt += 1) {
        if (!task || task.id !== requestedTask || generation !== requestedGeneration) return null;
        try {
          const run = await api('/tasks/' + encodeURIComponent(requestedTask) + '/analysis/' +
            encodeURIComponent(result.task.run_id) + '?refresh=force');
          if (run.task_id === requestedTask && run.run_id === result.task.run_id &&
              run.ocr_result_revision && run.ocr_result_revision === result.ocr_result_revision) {
            matchingRun = run;
            known = true;
            break;
          }
        } catch {
          known = false;
          break;
        }
        if (attempt < 2) {
          result = await api('/tasks/' + encodeURIComponent(requestedTask));
          if (!result.task.run_id) { known = true; break; }
        }
      }
    }
    if (!task || task.id !== requestedTask || generation !== requestedGeneration) return null;
    detail = result;
    task = detail.task;
    const claims = new Map();
    const decided = new Set();
    try {
      let cursor = null; const visited = new Set();
      do {
        const history = await api('/tasks/' + encodeURIComponent(requestedTask) + '/history' + (cursor ? '?cursor=' + encodeURIComponent(cursor) : ''));
        if (!task || task.id !== requestedTask || generation !== requestedGeneration) return null;
        for (const event of history.items || []) {
          for (const item of event.accepted_claims || []) claims.set(item.decision_id, item.claim);
          for (const decision of event.decisions || []) if (decision?.subject?.field === 'terms.groups') decided.add(decision.position_id);
        }
        cursor = history.next_cursor || null;
        if (cursor && visited.has(cursor)) throw new Error('Повтор курсора истории');
        if (cursor) visited.add(cursor);
      } while (cursor);
      acceptedClaims = claims;
      groupDecided = decided;
    } catch { acceptedClaims = new Map(); groupDecided = null; }
    ocrSnapshotKnown = known;
    lastRun = matchingRun;
    try {
      const feedPath = '/chats/' + encodeURIComponent(task.chat_id) + '/messages';
      const loaded = [];
      const visited = new Set();
      let cursor = null;
      do {
        const page = await api(feedPath + (cursor ? '?cursor=' + encodeURIComponent(cursor) : ''));
        if (!task || task.id !== requestedTask || generation !== requestedGeneration) return null;
        if (!Array.isArray(page.items)) throw new Error('Не удалось прочитать сообщения задачи');
        loaded.push(...page.items);
        cursor = page.next_cursor || null;
        if (cursor && visited.has(cursor)) throw new Error('Не удалось прочитать все страницы сообщений');
        if (cursor) visited.add(cursor);
      } while (cursor);
      chatMessages = loaded;
      feedComplete = true;
      const selected = loaded.filter(item => task.message_versions.includes(item.source_version_id));
      const selectedIds = new Set(selected.map(item => item.source_version_id));
      const missing = task.message_versions.filter(id => !selectedIds.has(id));
      if (missing.length) {
        selected.push(...materials.filter(item => missing.includes(item.source_version_id)));
      }
      materials = selected;
      materialsComplete = missing.length === 0;
    } catch (error) {
      if (!task || task.id !== requestedTask || generation !== requestedGeneration) return null;
      materialsComplete = false;
      feedComplete = false;
      // Keep the last known materials visible if the archive cannot be read.
      if (!materials.length) throw error;
    }
    if (!active || !detail.positions.some(p => p.position_id === active)) active = detail.positions[0]?.position_id || null;
    return detail;
  };
  // background: the periodic check keeps the screen as it is unless the data really changed, so it
  // cannot collapse sections, drop the selection or flash a status text; the server re-checks on every write.
  const refresh = async ({background = false} = {}) => {
    if (!task) return;
    if (refreshPromise) {
      // An explicit refresh must not be answered by a background one that may leave the screen untouched.
      if (!background && refreshPromise.background) await refreshPromise.catch(() => {});
      else return refreshPromise;
    }
    if (task.run_id && !background) {
      ocrSnapshotKnown = false;
      if (prepareAction) prepareAction.disabled = true;
      const status = element.querySelector('.run-state');
      if (status) status.textContent = 'Проверяется актуальность анализа…';
    }
    const request = (async () => {
      if (await readDetail() && (!background || signature() !== lastSignature)) render();
    })();
    request.background = background;
    refreshPromise = request;
    try { await request; } finally { if (refreshPromise === request) refreshPromise = null; }
  };
  const stop = () => {
    generation += 1;
    if (timer) clearTimeout(timer);
    if (freshnessTimer) clearTimeout(freshnessTimer);
    timer = null; freshnessTimer = null;
    document.removeEventListener('visibilitychange', onVisibilityChange);
    document.body?.classList?.remove('editor-open');
  };
  const scheduleFreshness = () => {
    if (freshnessTimer) clearTimeout(freshnessTimer);
    if (document.hidden || !task) return;
    const id = task.id;
    freshnessTimer = setTimeout(async () => {
      try {
        if (!task || task.id !== id || document.hidden) return;
        await refresh({background: true});
      } catch (error) { notify(error); }
      finally { if (task && task.id === id) scheduleFreshness(); }
    }, 15000);
  };
  const onVisibilityChange = () => {
    if (document.hidden) {
      if (timer) clearTimeout(timer);
      if (freshnessTimer) clearTimeout(freshnessTimer);
      timer = null; freshnessTimer = null;
      return;
    }
    refresh({background: true}).then(() => {
      scheduleFreshness();
      if (task?.run_id) return poll(task.run_id);
    }).catch(notify);
  };
  const load = async (next, selected = []) => {
    stop();
    const requestedGeneration = generation;
    refreshPromise = null;
    if (task) taskStates.set(task.id, {draftValues, dialogueDraft, sourceSelection, priorReasons, priorCriteria, dialoguePositions, dialogueQuestions});
    const previous = taskStates.get(next.id);
    task = next;
    materials = selected;
    active = null;
    fullScreen = true;
    lastRun = null;
    chatMessages = [];
    materialsComplete = false;
    feedComplete = false;
    draftValues = previous?.draftValues || new Map();
    dialogueDraft = previous?.dialogueDraft || '';
    sourceSelection = previous?.sourceSelection || new Map();
    priorReasons = previous?.priorReasons || new Map();
    priorCriteria = previous?.priorCriteria || new Map();
    dialoguePositions = previous?.dialoguePositions || null;
    dialogueQuestions = previous?.dialogueQuestions || new Set();
    const catalog = await api('/product-groups').catch(() => null);
    if (generation !== requestedGeneration) return;
    productGroups = catalog?.items ?? null;
    productGroupWords = catalog?.keywords ?? {};
    await refresh();
    if (generation !== requestedGeneration) return;
    document.addEventListener('visibilitychange', onVisibilityChange);
    scheduleFreshness();
    if (task.run_id) await poll(task.run_id);
  };

  const fields = [
    ['company.name','Название компании'],
    ['company.inn','ИНН'],
    ['company.kpp','КПП'],
    ['company.ogrn','ОГРН / ОГРНИП'],
    ['bank.bik','БИК'],
    ['bank.account','Расчётный счёт'],
    ['terms.source_rate','Входящая ставка, %'],
    ['terms.source_rate_original','Исходная формулировка ставки'],
    ['terms.markup_pp','Наценка, п.п.'],
    ['terms.final_rate','Исходящая ставка, %'],
    ['terms.subject','Предмет'],
    ['terms.payment_purpose','Назначение платежа'],
    ['terms.delivery_original','Срок выдачи'],
    ['terms.delivery_days_min','Срок от, дней'],
    ['terms.delivery_days_max','Срок до, дней'],
    ['terms.delivery_day_type','Тип дней'],
    ['terms.vat_condition','Условие НДС'],
    ['terms.company_vat','НДС компании'],
    ['terms.restrictions','Ограничения'],
    ['terms.amount','Сумма'],
    ['terms.minimum','Минимум'],
    ['terms.currency','Валюта'],
    ['terms.color','Светофор'],
    ['terms.conditions','Дополнительные условия'],
    ['invoice.number','Номер счёта'],
    ['invoice.date','Дата счёта'],
    ['invoice.due_date','Оплатить до'],
    ['invoice.amount','Сумма счёта'],
    ['invoice.currency','Валюта счёта'],
    ['invoice.subject','Предмет счёта'],
    ['invoice.vat','НДС счёта'],
    ['invoice.description','Описание счёта'],
    ['client_text','Текст для клиента'],
  ];
  const stateLabel = {
    draft: 'Черновик', needs_review: 'Нужна проверка', ready: 'Готово к подтверждению',
    checked: 'Проверено', submitting: 'Запись', partial: 'Частично записано',
    unknown: 'Результат неизвестен', saved: 'Записано и сверено', already_accounted: 'Уже учтена'
  };
  const getValue = (position, key) => {
    if (key === 'client_text') return position.client_text ?? '';
    const [group, name] = key.split('.');
    return position.card[group]?.[name] ?? '';
  };
  // Required before a position can be prepared for writing: the same fields the local service checks.
  // The incoming rate is not among them: a request without a rate is normal, the price is negotiated.
  const requiredKeys = ['company.name', 'company.inn', 'bank.bik', 'bank.account'];
  const fieldName = key => fields.find(([name]) => name === key)?.[1] || key;
  const missingRequired = cache => requiredKeys.filter(key => !String(cache.values[key] ?? '').trim());
  const renderOcr = container => {
    const box = el('details', null, 'ocr-panel');
    box.append(el('summary', 'Распознавание файлов'));
    if (!ocrSnapshotKnown) {
      box.append(el('p', 'Состояние распознавания неизвестно. Обновите задачу.', 'warning'));
      container.append(box);
      return;
    }
    const issueLabels = {unsupported:'неподдерживаемый формат',file_missing:'файл недоступен',corrupt:'повреждённый файл',timeout:'превышено время',resource_limit:'ограничение ресурсов',page_limit:'ограничение страниц',pixel_limit:'ограничение изображения',render_failed:'ошибка отображения',ocr_failed:'ошибка OCR',unreadable:'неразборчиво',coverage_unknown:'полнота неизвестна'};
    const states = {complete:'завершено',partial:'частично',failed:'ошибка',not_attempted:'не выполнялось',present:'есть',empty:'отсутствует',not_applicable:'не применимо',unknown:'неизвестно'};
    const label = value => states[value] || 'ошибка контракта';
    const issues = values => values.map(value => issueLabels[value] || 'ошибка контракта').join(', ');
    if (!detail.ocr_documents.length) box.append(el('p', 'Результатов распознавания пока нет.'));
    for (const doc of detail.ocr_documents) {
      const section = el('div', null, 'ocr-document');
      const file = materials.flatMap(m => m.attachments || []).find(f => f.version_id === doc.file_version_id);
      section.append(el('strong', file?.name || 'Файл'));
      section.append(el('p', 'Состояние: ' + label(doc.status)));
      if (file?.received === 'saved') {
        const link = el('a', 'Открыть оригинал для проверки');
        link.href = '/local/v1/files/' + encodeURIComponent(file.id) + '/preview?version_id=' + encodeURIComponent(file.version_id);
        link.target = '_blank'; link.rel = 'noopener noreferrer'; section.append(link);
      }
      if (doc.total_pages == null) section.append(el('p', 'Общее число страниц неизвестно.'));
      for (const page of doc.pages || []) {
        const line = el('details');
        line.append(el('summary', 'Страница ' + page.page_number + ' · текстовый слой: ' + label(page.text_layer_state) + ' · OCR: ' + label(page.ocr_state) + ' · покрытие: ' + label(page.coverage)));
        if (page.text_layer) line.append(el('p', 'Текстовый слой'), el('pre', page.text_layer));
        if (page.ocr_text) line.append(el('p', 'OCR'), el('pre', page.ocr_text));
        if (!page.text_layer && !page.ocr_text) line.append(el('p', 'Текст отсутствует'));
        if (page.issues?.length) line.append(el('p', 'Причины: ' + issues(page.issues)));
        section.append(line);
      }
      if (doc.issues?.length) section.append(el('p', 'Причины: ' + issues(doc.issues)));
      box.append(section);
    }
    container.append(box);
  };
  const displayMaterials = (container, position = null) => {
    const box = el('details', null, 'materials');
    box.open = true;
    box.append(el('summary', 'Выбранные сообщения и файлы'));
    for (const sourceId of task.message_versions) {
      const item = materials.find(x => x.source_version_id === sourceId);
      const source = el('article', null, 'material');
      source.append(el('strong', item?.author || 'Сообщение'));
      if (item?.sent_at) source.append(el('time', item.sent_at));
      const body = el('p');
      if (item?.text) {
        // The recognised fragments of the open draft are marked in the one copy of the source text.
        const fragments = (position?.raw_claims || []).filter(claim => claim.source_type === 'message' && claim.reference_id === sourceId).flatMap(claim => [claim.excerpt, claim.value]);
        const parts = highlightParts(item.text, fragments);
        if (parts.every(part => !part.mark)) body.textContent = item.text;
        else for (const part of parts) body.append(el(part.mark ? 'mark' : 'span', part.text));
      } else body.textContent = 'Сообщение без текста';
      source.append(body);
      for (const file of item?.attachments || []) {
        if (!task.file_versions.includes(file.version_id)) continue;
        const line = el('p');
        line.append(el('span', (file.name || 'Файл') + ' · ' + (file.received === 'saved' ? 'доступен' : 'ожидается')));
        if (file.received === 'saved') {
          const a = el('a', 'Открыть оригинал');
          a.href = '/local/v1/files/' + encodeURIComponent(file.id) + '/preview?version_id=' + encodeURIComponent(file.version_id);
          a.target = '_blank';
          a.rel = 'noopener noreferrer';
          line.append(' ', a);
        }
        source.append(line);
      }
      box.append(source);
    }
    container.append(box);
  };
  const claimComposition = container => {
    const panel = el('details', null, 'claim-composition');
    panel.append(el('summary', 'Состав возможного захвата'));
    panel.append(el('p', 'Предварительный просмотр: фактический захват и его проверка выполняются отдельно.'));
    const choice = el('select'); choice.setAttribute('aria-label', 'Исходник для состава захвата');
    for (const source of task.message_versions) {
      const item = materials.find(m => m.source_version_id === source);
      const option = el('option', (item?.text || item?.author || 'Сообщение').slice(0,120)); option.value = source; choice.append(option);
    }
    const results = el('div');
    panel.append(choice, button('Показать состав', async () => {
      const taskId = task.id, revision = task.revision, source = choice.value;
      results.replaceChildren(el('p', 'Загрузка состава…'));
      let cursor = null, fingerprint = null; const members = [], seen = new Set(); let problems = null;
      try {
        do {
          const query = '?source_version_id=' + encodeURIComponent(source) + (cursor ? '&cursor=' + encodeURIComponent(cursor) : '');
          const page = await api('/tasks/' + encodeURIComponent(taskId) + '/claim-composition' + query);
          if (!task || task.id !== taskId || task.revision !== revision) throw new Error('Задача изменилась');
          if (page.task_id !== taskId || page.task_revision !== revision || page.source_version_id !== source || (fingerprint && fingerprint !== page.component_fingerprint)) throw new Error('Состав изменился');
          fingerprint = page.component_fingerprint; members.push(...page.members);
          if (problems && JSON.stringify(problems) !== JSON.stringify(page.problems)) throw new Error('Состав изменился');
          problems = page.problems; cursor = page.next_cursor;
          if (cursor && seen.has(cursor)) throw new Error('Повтор курсора');
          if (cursor) seen.add(cursor);
        } while (cursor);
      } catch {
        results.replaceChildren(el('p', 'Состав недоступен или изменился. Повторите просмотр; полнота не подтверждена.', 'warning')); return;
      }
      results.replaceChildren(el('p', 'Участников: ' + members.length + '. Выбор для анализа не подтверждает связь.'));
      for (const member of members) {
        const item = materials.find(m => m.source_version_id === member.source_version_id);
        results.append(el('p', (member.selected ? 'Выбран' : 'Не выбран') + ' · чат ' + member.chat_id + ' · сообщение ' + member.message_id + (item?.text ? ' · ' + item.text : '')));
      }
      const names = {missing_parent:'исходное сообщение недоступно',unknown_parent:'исходное сообщение неизвестно',attachment:'проблема вложения',other:'другая проблема'};
      for (const problem of problems || []) results.append(el('p', (names[problem.type] || 'неизвестная проблема') + ' · чат ' + problem.member_chat_id + ' · сообщение ' + problem.member_message_id + (problem.attachment_state ? ' · ' + problem.attachment_state : ''), 'warning'));
    }), results);
    container.append(panel);
  };
  const reselectSources = container => {
    if (!detail.source_changed) return;
    const panel = el('details', null, 'source-reselection');
    panel.open = true;
    panel.append(el('summary', 'Обновить состав задачи'));
    panel.append(el('p', 'Отметьте актуальные версии сообщений и файлов. Новые версии не выбираются автоматически.'));
    if (!feedComplete) {
      panel.append(el('p', 'Не удалось полностью прочитать ленту. Повторите обновление перед выбором новых версий.', 'warning'));
      container.append(panel);
      return;
    }
    const latest = new Map();
    const groups = new Map();
    for (const message of chatMessages) {
      if (!groups.has(message.id)) groups.set(message.id, []);
      groups.get(message.id).push(message);
    }
    for (const [id, versions] of groups) {
      if (versions.some(message => (message.problems || []).includes('source_order_ambiguous'))) continue;
      const explicit = versions.some(message => typeof message.is_current === 'boolean');
      const candidates = versions.filter(message => message.is_current === true);
      if (explicit && candidates.length === 1) latest.set(id, candidates[0]);
      else if (!explicit) latest.set(id, versions.at(-1));
    }
    if (latest.size < groups.size) panel.append(el('p', 'Для некоторых сообщений порядок версий не подтверждён; они недоступны для выбора.', 'warning'));
    const choices = [];
    for (const message of latest.values()) {
      const row = el('div', null, 'source-choice');
      const label = el('label');
      const check = el('input'); check.type = 'checkbox';
      const sourceKey = 'source:' + message.source_version_id;
      check.checked = sourceSelection.has(sourceKey) ? sourceSelection.get(sourceKey) : task.message_versions.includes(message.source_version_id);
      check.addEventListener('change', () => sourceSelection.set(sourceKey, check.checked));
      label.append(check, el('span', message.text || message.author || 'Сообщение без текста'));
      row.append(label);
      if (!check.checked && materials.some(item => item.id === message.id)) row.append(el('small', 'Новая версия исходного сообщения'));
      choices.push({message, check, files: []});
      for (const file of message.attachments || []) {
        const fileLabel = el('label');
        const selected = el('input'); selected.type = 'checkbox';
        const fileKey = 'file:' + file.version_id;
        selected.checked = sourceSelection.has(fileKey) ? sourceSelection.get(fileKey) : task.file_versions.includes(file.version_id);
        selected.disabled = file.received !== 'saved';
        selected.addEventListener('change', () => {
          sourceSelection.set(fileKey, selected.checked);
          if (selected.checked) { check.checked = true; sourceSelection.set(sourceKey, true); }
        });
        fileLabel.append(selected, el('span', (file.name || 'Файл') + (file.received === 'saved' ? '' : ' · ожидается')));
        row.append(fileLabel);
        choices.at(-1).files.push({file, check: selected});
      }
      panel.append(row);
    }
    const oldLinks = detail.links.filter(link => !latest.has(materials.find(m => m.source_version_id === link.source_version_id)?.id)
      || latest.get(materials.find(m => m.source_version_id === link.source_version_id)?.id)?.source_version_id !== link.source_version_id);
    if (oldLinks.length)
      panel.append(el('p', 'Связи прежней версии потребуется проверить после обновления. Затронуто связей: ' + oldLinks.length, 'warning'));
    panel.append(button('Сохранить выбранные версии', async () => {
      const selected = choices.filter(choice => choice.check.checked);
      const messageVersions = selected.map(choice => choice.message.source_version_id);
      if (!messageVersions.length) { notify('Выберите хотя бы одно сообщение'); return; }
      const fileVersions = selected.flatMap(choice => choice.files.filter(item => item.check.checked).map(item => item.file.version_id));
      const instructionScope = task.instruction_scope.kind === 'selected_sources'
        ? {kind:'selected_sources', source_version_ids:messageVersions, position_ids:[]}
        : task.instruction_scope;
      await submit(path() + '/selection', {
        expected_revision:task.revision, message_versions:messageVersions, file_versions:fileVersions,
        instruction:task.instruction, title:task.title, instruction_scope:instructionScope,
        kind:task.kind, source_rate:task.source_rate, final_rate:task.final_rate, markup_pp:task.markup_pp,
      }, 'PATCH');
      sourceSelection.clear();
      await refresh();
      notify('Состав задачи обновлён. Проверьте связи и данные заявки.');
    }));
    container.append(panel);
  };
  const showRun = container => {
    if (!task.run_id) {
      // No run yet: the operator may have declined the question about sending the data to the model.
      if (!detail.positions.length) container.append(el('p', 'Разбор не запущен: выбранное ещё не отправлено в модель. Нажмите «Запустить разбор» — перед отправкой будет вопрос о согласии. Можно и добавить пустую заявку вручную.', 'muted'));
      return;
    }
    if (!ocrSnapshotKnown || !lastRun) {
      container.append(el('p', 'Состояние анализа и актуальность неизвестны. Обновите задачу.', 'warning'));
      container.append(button('Проверить снова', async () => { await refresh(); await poll(task.run_id); }));
      return;
    }
    const states = {queued:'в очереди',running:'выполняется',cancel_requested:'отмена запрошена',cancelled:'отменён',completed:'завершён',failed:'ошибка',interrupted:'прерван'};
    const freshness = {current:'подтверждена',stale:'устарела',unknown:'неизвестна'};
    const application = {pending:'ожидается',applied:'применён локально',not_applied:'не применён'};
    const provider = {not_sent:'не отправлен',sent:'отправлен',response_received:'ответ получен',unknown:'результат обращения неизвестен'};
    const safe = (map, value) => map[value] || 'ошибка контракта';
    container.append(el('p', 'Анализ: ' + safe(states,lastRun.state) + ' · актуальность: ' + safe(freshness,lastRun.freshness) + ' · результат: ' + safe(application,lastRun.application) + ' · провайдер: ' + safe(provider,lastRun.provider_state), 'run-state'));
    if (lastRun.state === 'cancel_requested') container.append(el('p', 'Запрос отмены не подтверждает остановку обработки.'));
    if (lastRun.provider_state === 'unknown') container.append(el('p', 'Обработка провайдером неизвестна; новый разбор запускается только вручную.', 'warning'));
    if (!lastRun.files?.length) container.append(el('p', 'Файлы не выбраны; OCR не требуется.'));
    const errorLabels = {file_missing:'файл недоступен',file_corrupt:'файл повреждён',unsupported_format:'неподдерживаемый формат',encrypted_file:'файл зашифрован',file_too_large:'файл слишком велик',page_limit:'превышено ограничение страниц',pixel_limit:'превышено ограничение изображения',time_limit:'превышено время',memory_limit:'превышен предел памяти',ocr_engine_error:'ошибка OCR',hash_mismatch:'файл изменился',budget_exceeded:'превышен бюджет обработки',rate_limited:'ограничение частоты',provider_unavailable:'провайдер недоступен',timeout:'истекло время ожидания',connection_lost:'соединение потеряно',invalid_response:'неверный ответ',incomplete_response:'неполный ответ',invalid_references:'недопустимые ссылки в ответе',internal_error:'внутренняя ошибка',authentication:'ошибка авторизации',forbidden:'доступ запрещён',render_failed:'ошибка отображения',incomplete_read:'прочитано не полностью',resource_limit:'ограничение ресурсов',network_error:'ошибка сети'};
    const errorText = error => error ? (errorLabels[error.code] || 'ошибка контракта') : '';
    const fileStates = {pending:'ожидает',processing:'обрабатывается',complete:'обработан',partial:'частично',failed:'ошибка',not_attempted:'не обработан',cancelled:'отменён',interrupted:'прерван'};
    for (const file of lastRun.files || []) {
      const source = materials.flatMap(m => m.attachments || []).find(f => f.version_id === file.file_version_id);
      container.append(el('p', (source?.name || 'Файл') + ': ' + safe(fileStates,file.state) + (file.error ? ' · ' + errorText(file.error) : '')));
    }
    if (lastRun.error) container.append(el('p', 'Ошибка анализа: ' + errorText(lastRun.error), 'warning'));
    if (lastRun.error && task.run_id) {
      loadFailure(task.run_id);
      const failure = failures.get(task.run_id);
      if (failure) {
        container.append(el('p', 'Причина: ' + failure.detail + (failure.http_status ? ` (HTTP ${failure.http_status})` : ''), 'warning failure-detail'));
        if (failure.content) {
          const raw = el('details', null, 'failure-raw');
          raw.append(el('summary', 'Ответ модели (не применён)'), el('pre', failure.content));
          container.append(raw);
        }
      }
    }
    if (['queued','running','cancel_requested'].includes(lastRun.state)) {
      container.append(button('Отменить анализ', async () => {
        await submit(path() + '/analysis/' + encodeURIComponent(task.run_id) + '/cancel', { expected_revision: task.revision });
        await refresh();
      }));
    }
  };
  // An active run is polled steadily; an unconfirmed state is retried with growing pauses and then
  // left to the "Check again" button instead of reloading the screen forever.
  const poll = async (runId, attempt = 0) => {
    if (timer) clearTimeout(timer);
    const expectedTask = task.id;
    const expectedGeneration = generation;
    try {
      await refresh({background: true});
      if (!task || task.id !== expectedTask || generation !== expectedGeneration || task.run_id !== runId) return;
      const active = ['queued', 'running', 'cancel_requested'].includes(lastRun?.state);
      if (document.hidden || !(active || (!ocrSnapshotKnown && attempt < 5))) return;
      const pause = active ? 1500 : Math.min(2000 * 2 ** attempt, 15000);
      timer = setTimeout(() => poll(runId, active ? 0 : attempt + 1).catch(notify), pause);
    } catch (error) { notify(error); }
  };
  const startAnalysis = async () => {
    const result = await submit(path() + '/analysis', { expected_revision: task.revision });
    lastRun = { state: result.state };
    await poll(result.run_id);
  };
  // The one place that asks for consent before the selected data leaves the computer.
  const analyze = async () => {
    if (!task || ['queued', 'analyzing', 'completed', 'deferred'].includes(task.state)) return;
    const consent = window.confirm('Сообщения, извлечённый текст и изображения выбранных файлов будут переданы в OpenRouter для анализа. Продолжить?');
    if (consent) await startAnalysis();
  };
  const makeDraft = async sourceId => {
    if (!sourceId) throw new Error('Выберите сообщение для новой заявки.');
    const result = await submit(path() + '/drafts', { expected_revision: task.revision, source_version_id: sourceId, reason: null });
    active = result.draft.position_id;
    await refresh();
  };
  const getInputs = position => {
    let cache = draftValues.get(position.position_id);
    if (!cache || cache.revision !== position.revision && !cache.dirty) {
      const values = Object.fromEntries(fields.map(([key]) => [key, getValue(position, key)]));
      const explicitlyCleared = field => (position.card.provenance || []).some(item => item.field === field && item.value === null && item.source?.type === 'user');
      for (const [field, parameter] of [['terms.source_rate','source_rate'], ['terms.final_rate','final_rate'], ['terms.markup_pp','markup_pp']]) {
        if (!values[field] && !explicitlyCleared(field) && task[parameter] != null) values[field] = task[parameter];
      }
      // The model's candidates fill what is still empty; the operator corrects them and confirms.
      const prefill = {}, attached = {};
      for (const [key, item] of planPrefill(position.raw_claims, fields.map(([name]) => name))) {
        if (String(values[key] ?? '').trim() || explicitlyCleared(key)) continue;
        prefill[key] = item;
        if (item.state === 'conflict') continue;
        values[key] = item.value;
        if (!item.changed && item.claim && ['message', 'file'].includes(item.claim.source_type) && !['company.kpp', 'company.ogrn'].includes(key)) attached[key] = item.claim;
      }
      const rates = checkRates(values['terms.source_rate'], values['terms.markup_pp'], values['terms.final_rate']);
      const automaticFinal = !values['terms.final_rate'] && !explicitlyCleared('terms.final_rate') && rates.calculated !== undefined;
      if (automaticFinal) values['terms.final_rate'] = rates.calculated;
      const suggestedKind = position.card.kind || task.kind || '';
      const groups = (position.card.group_items || []).map(item => ({...item}));
      // Groups are suggested only for a position nobody has decided about yet: no groups and no group decisions.
      let groupSuggestion = [];
      if (productGroups && !groups.length && groupDecided && !groupDecided.has(position.position_id)) {
        const single = (detail.positions || []).length === 1;
        groupSuggestion = suggestGroups({
          purpose: ['terms.payment_purpose', 'terms.subject', 'invoice.subject', 'invoice.description'].map(key => values[key]),
          messages: single ? task.message_versions.map(id => materials.find(item => item.source_version_id === id)?.text) : [],
          claims: position.raw_claims || [], groups: productGroups, keywords: productGroupWords,
        });
        for (const item of groupSuggestion) groups.push({item_id: crypto.randomUUID(), value: item.group});
      }
      const hasPrefill = (suggestedKind !== (position.card.kind || '')) || fields.some(([key]) => values[key] !== getValue(position, key)) || groupSuggestion.length > 0;
      cache = { revision: position.revision, values, automaticFinal, rateClears: {}, rateEditSequence: 0, finalCleared: explicitlyCleared('terms.final_rate'), groups, groupSuggestion, claims: attached, prefill, kind: suggestedKind, requestType: requestTypeOf(position), dirty: hasPrefill };
      // The form as first shown: a prefill alone is rebuilt from the model's answer and is not the operator's edit.
      cache.initial = formKey(cache);
      draftValues.set(position.position_id, cache);
    }
    return cache;
  };
  // The saved form folded into a short read-only summary; the operator can open it again.
  const savedSummary = (position, cache, container) => {
    const box = el('section', null, 'card-summary');
    const head = el('div', null, 'summary-head');
    head.append(el('h3', 'Данные заявки'), el('span', '✓ Сохранено', 'saved-badge'));
    head.append(button('Изменить', async () => { formClosed.delete(position.position_id); render(); }, 'button-secondary'));
    box.append(head);
    const value = key => String(cache.values[key] ?? '').trim();
    const colour = {green: 'зелёный', yellow: 'жёлтый'};
    const percent = key => value(key) ? value(key) + ' %' : '';
    const items = [
      ['Тип запроса', Object.fromEntries(REQUEST_TYPES)[cache.requestType]],
      ['Тип заявки', {company: 'Компания', invoice: 'Счёт'}[cache.kind] || 'не выбран'],
      ['Компания', value('company.name')], ['ИНН', value('company.inn')], ['КПП', value('company.kpp')], ['ОГРН / ОГРНИП', value('company.ogrn')],
      ['БИК', value('bank.bik')], ['Расчётный счёт', value('bank.account')],
      ['Входящая ставка', percent('terms.source_rate') || 'не указана (торг)'], ['Наценка, п.п.', value('terms.markup_pp')],
      ['Исходящая ставка', percent('terms.final_rate')],
      ['Предмет', value('terms.subject')], ['Срок выдачи', value('terms.delivery_original')],
      ['Условие НДС', value('terms.vat_condition')], ['НДС компании', value('terms.company_vat')],
      ['Светофор', colour[value('terms.color')] || ''],
      ...(cache.kind === 'invoice' ? [['Номер счёта', value('invoice.number')], ['Сумма счёта', value('invoice.amount')]] : []),
    ].filter(([, text]) => text);
    const grid = el('dl', null, 'summary-grid');
    for (const [label, text] of items) {
      const row = el('div'); row.append(el('dt', label), el('dd', text)); grid.append(row);
    }
    for (const key of missingRequired(cache)) {
      const row = el('div', null, 'missing'); row.append(el('dt', fieldName(key)), el('dd', 'не заполнено')); grid.append(row);
    }
    box.append(grid);
    if (cache.groups.length) {
      const chips = el('div', null, 'group-chips readonly');
      for (const item of cache.groups) chips.append(el('span', item.value, 'group-chip selected'));
      box.append(chips);
    } else box.append(el('p', 'Товарные группы: не выбраны. Выбрать — «Изменить».', 'summary-text'));
    if (value('client_text')) box.append(el('p', value('client_text'), 'summary-text'));
    if (!missingRequired(cache).length && !['already_accounted','submitting','saved','partial','unknown'].includes(position.status)) box.append(el('p', 'Следующий шаг — «Отправить на сервер».', 'summary-next'));
    container.append(box);
  };
  const buildForm = (position, container) => {
    const cache = getInputs(position);
    if (formClosed.has(position.position_id) && !cache.dirty) { saveForm = null; savedSummary(position, cache, container); return; }
    const form = el('form', null, 'card-form');
    const formHead = el('div', null, 'form-head');
    formHead.append(el('h3', 'Данные заявки'));
    // The two choices that decide how the request is handled stand first, above every field.
    const types = el('div', null, 'form-types');
    form.append(formHead, types);
    // The "what is left" line follows the typing: it is rebuilt from the current values on every edit.
    const describeForm = () => {
      const planned = Object.entries(cache.prefill || {});
      const review = planned.filter(([, item]) => item.state !== 'ok').map(([key]) => fieldName(key));
      const lackingRequired = missingRequired(cache).filter(key => cache.prefill?.[key]?.state !== 'conflict').map(fieldName);
      const notFound = (cache.kind === 'invoice' ? ['invoice.number', 'invoice.amount'] : [])
        .filter(key => !String(cache.values[key] ?? '').trim() && cache.prefill?.[key]?.state !== 'conflict').map(fieldName);
      const noFinal = Boolean(String(cache.values['terms.source_rate'] ?? '').trim()) && !String(cache.values['terms.final_rate'] ?? '').trim();
      if (!(planned.length || lackingRequired.length || notFound.length || noFinal)) return null;
      return {
        tone: review.length || lackingRequired.length ? 'attention' : 'ok',
        text: (planned.length ? `Из текста заполнено полей: ${planned.filter(([, item]) => item.state !== 'conflict').length}.` : '') +
          (review.length ? ` Проверьте: ${review.join(', ')}.` : '') + (lackingRequired.length ? ` Обязательно заполнить: ${lackingRequired.join(', ')}.` : '') +
          (notFound.length ? ` Не найдено в тексте: ${notFound.join(', ')}.` : '') + (noFinal ? ' Исходящая ставка не указана (желательно).' : ''),
      };
    };
    let summaryLine = null;
    {
      const description = describeForm();
      if (description) {
        summaryLine = el('p', null, 'prefill-summary');
        summaryLine.setAttribute('data-tone', description.tone);
        summaryLine.textContent = description.text;
        form.append(summaryLine);
      }
    }
    const syncNotes = () => {
      const description = describeForm();
      if (summaryLine) {
        summaryLine.hidden = !description;
        if (description) { summaryLine.setAttribute('data-tone', description.tone); summaryLine.textContent = description.text; }
      }
      footerSync?.();
    };
    const kindLabel = el('label', 'Тип заявки');
    const kind = el('select');
    for (const [value, label] of [['','Не выбран'],['company','Компания'],['invoice','Счёт']]) {
      const option = el('option', label); option.value = value; kind.append(option);
    }
    kind.value = cache.kind;
    let syncKind = () => {};
    kind.addEventListener('change', () => { cache.kind = kind.value; cache.dirty = true; syncKind(); });
    kindLabel.append(kind);
    const requestLabel = el('label', 'Тип запроса');
    const requestType = el('select'); requestType.name = 'request_type';
    for (const [value, label] of REQUEST_TYPES) { const option = el('option', label); option.value = value; requestType.append(option); }
    requestType.value = cache.requestType;
    requestType.addEventListener('change', () => { cache.requestType = requestType.value; cache.dirty = true; });
    requestLabel.append(requestType);
    types.append(requestLabel, kindLabel);
    const inputs = {};
    const rateWarning = el('p', '', 'warning');
    const rateSuggestion = el('p', '', 'hint');
    const applyRate = button('Применить расчёт', () => {
      const result = checkRates(cache.values['terms.source_rate'], cache.values['terms.markup_pp'], '');
      if (result.calculated === undefined) return;
      cache.values['terms.final_rate'] = result.calculated; inputs['terms.final_rate'].value = result.calculated;
      cache.automaticFinal = true; cache.finalCleared = false; cache.dirty = true; delete cache.claims['terms.final_rate']; updateRates();
    });
    const updateRates = () => {
      let result = checkRates(cache.values['terms.source_rate'], cache.values['terms.markup_pp'], cache.automaticFinal ? '' : cache.values['terms.final_rate']);
      if ((cache.automaticFinal || (!cache.finalCleared && !cache.values['terms.final_rate']?.trim())) && result.calculated !== undefined) {
        cache.values['terms.final_rate'] = result.calculated; cache.automaticFinal = true;
        if (inputs['terms.final_rate']) inputs['terms.final_rate'].value = result.calculated;
        delete cache.claims['terms.final_rate']; cache.dirty = true;
      } else if (cache.automaticFinal && result.calculated === undefined) {
        cache.values['terms.final_rate'] = ''; if (inputs['terms.final_rate']) inputs['terms.final_rate'].value = '';
      }
      const current = checkRates(cache.values['terms.source_rate'], cache.values['terms.markup_pp'], cache.values['terms.final_rate']);
      rateWarning.textContent = current.message;
      rateSuggestion.textContent = current.calculated !== undefined ? 'Расчёт по входящей ставке и наценке: ' + current.calculated + ' %' : '';
      applyRate.disabled = current.calculated === undefined || (!cache.finalCleared && cache.automaticFinal);
    };
    const labels = new Map(fields);
    // Fixed vocabularies are choices, not free text: the server accepts only these values.
    const choices = {
      'terms.color': [['', 'не указан'], ['green', 'зелёный'], ['yellow', 'жёлтый']],
      // The portal's own list; an empty choice leaves the VAT untouched.
      'terms.vat_condition': [['', 'Не менять / не указан'], ...VAT_VALUES.map(value => [value, value])],
      'terms.company_vat': [['', 'Не менять / не указан'], ...VAT_VALUES.map(value => [value, value])],
      // The card's own list of delivery terms: the server takes exactly these values.
      'terms.delivery_original': [['', 'Не указан'], ...DELIVERY_VALUES.map(value => [value, value])],
      'terms.delivery_day_type': [['', 'не указан'], ['working', 'рабочие'], ['calendar', 'календарные'], ['unspecified', 'не уточнено']],
    };
    let bankNoteUpdate = null;
    const makeRow = key => {
      const label = labels.get(key);
      const required = requiredKeys.includes(key);
      const row = el('label', null, required ? 'field required' : 'field');
      row.append(el('span', required ? label + ' *' : label));
      const multiline = ['terms.conditions','terms.payment_purpose','terms.restrictions','invoice.description','client_text'].includes(key);
      let note = null;
      const notes = [];
      const input = el(choices[key] ? 'select' : multiline ? 'textarea' : 'input');
      if (choices[key]) {
        const known = new Set(choices[key].map(([value]) => value));
        for (const [value, text] of choices[key]) { const option = el('option', text); option.value = value; input.append(option); }
        // A value that is not in the list stays visible instead of being lost.
        if (cache.values[key] && !known.has(cache.values[key])) { const option = el('option', cache.values[key]); option.value = cache.values[key]; input.append(option); }
      }
      input.name = key; input.value = cache.values[key] ?? '';
      input.autocomplete = 'off';
      if (key === 'bank.bik' || key === 'bank.account' || key === 'company.inn') input.inputMode = 'numeric';
      const onEdit = () => {
        const isRate = ['terms.source_rate','terms.markup_pp','terms.final_rate'].includes(key);
        if (isRate) {
          if (!input.value.trim() && cache.values[key]?.trim()) cache.rateClears[key] = ++cache.rateEditSequence;
          else if (input.value.trim()) delete cache.rateClears[key];
        }
        cache.values[key] = input.value; delete cache.claims[key]; cache.dirty = true;
        if (key === 'bank.bik' || key === 'bank.account') bankNoteUpdate?.();
        syncNotes();
        if (cache.prefill?.[key]) { delete cache.prefill[key]; if (note) note.hidden = true; }
        if (key === 'terms.final_rate') { cache.automaticFinal = false; cache.finalCleared = !input.value.trim(); }
        if (isRate) updateRates();
      };
      input.addEventListener('input', onEdit);
      if (choices[key]) input.addEventListener('change', onEdit);
      inputs[key] = input; row.append(input);
      const planned = cache.prefill?.[key];
      if (planned) {
        note = el('small', null, 'prefill-note ' + planned.state);
        if (planned.state === 'conflict') {
          note.append(el('span', 'Найдено несколько значений, выберите: '));
          for (const option of planned.alternatives) {
            note.append(button(option.value, async () => {
              cache.values[key] = option.value; delete cache.prefill[key]; cache.dirty = true;
              if (!option.changed && ['message', 'file'].includes(option.claim.source_type) && !['company.kpp', 'company.ogrn'].includes(key)) cache.claims[key] = option.claim;
              render();
            }, 'choice'));
          }
        } else {
          note.textContent = {ok: 'из текста', uncertain: 'из текста · модель не уверена, проверьте', check: 'из текста · проверьте формат'}[planned.state] +
            (planned.excerpt ? ' · «' + planned.excerpt + '»' : '');
        }
        notes.push(note);
      }
      const evidence = (position.card.provenance || []).filter(x => x.field === key);
      if (evidence.length) notes.push(el('small', 'Источник: ' + evidence.map(x => x.source?.type === 'user' ? 'подтверждено оператором' : x.source?.type === 'file' ? 'файл' : 'сообщение').join(', ')));
      for (const assertion of evidence) {
        const claim = acceptedClaims.get(assertion.source?.decision_id);
        if (claim) notes.push(el('small', 'Принятый кандидат: ' + ({message: 'сообщение', file: 'файл'}[claim.source_type] || claim.source_type) + (claim.page ? ' · стр. ' + claim.page : '') + (claim.excerpt ? ' · фрагмент: ' + claim.excerpt : '')));
      }
      // All notes of a field share the third subgrid row; separate cells would overlap.
      if (notes.length) { const box = el('div', null, 'field-notes'); for (const item of notes) box.append(item); row.append(box); }
      return row;
    };
    const group = (title, keys, cls = '') => {
      const box = el('fieldset', null, 'form-group ' + cls);
      box.append(el('legend', title));
      for (const key of keys) box.append(makeRow(key));
      form.append(box);
      return box;
    };
    // What the client sees and what the server needs first; everything rare is folded below.
    group('Компания', ['company.name', 'company.inn', 'company.kpp', 'company.ogrn'], 'grid');
    const bank = group('Реквизиты для оплаты', ['bank.bik', 'bank.account'], 'grid');
    // The key check runs as the numbers are typed or prefilled. It informs; it never blocks saving.
    const bankInfo = el('p', '', 'hint bank-note');
    const showBankNote = () => {
      const note = bankNote(cache.values['bank.bik'], cache.values['bank.account']);
      bankInfo.textContent = note.text;
      bankInfo.className = 'hint bank-note ' + note.tone;
    };
    bankNoteUpdate = showBankNote;
    showBankNote();
    bank.append(bankInfo);
    const terms = group('Цена и условия для клиента', ['terms.source_rate', 'terms.source_rate_original', 'terms.markup_pp', 'terms.final_rate', 'terms.subject', 'terms.delivery_original', 'terms.vat_condition', 'terms.company_vat', 'terms.color'], 'grid');
    updateRates();
    // The calculation line and its button share one row instead of three full-width blocks.
    const rateCalc = el('div', null, 'rate-calc');
    rateCalc.append(rateWarning, rateSuggestion, applyRate);
    terms.append(rateCalc);
    terms.append(el('p', 'Сохранённый итог остаётся указанным значением. Для нового расчёта очистите его и примените расчёт.', 'hint'));
    const buildGroups = () => {
      const groupSection = el('fieldset', null, 'groups');
      groupSection.append(el('legend', 'Товарные группы'));
      if (productGroups) {
        // Compact chips instead of a column of checkboxes; a chosen group is highlighted.
        const suggested = new Map((cache.groupSuggestion || []).map(item => [item.group, item]));
        if (suggested.size) {
          const reasons = [...suggested.values()].map(item => {
            const quoted = item.words.length ? item.words : item.model ? [item.model] : [];
            return item.group + (quoted.length ? ' (' + quoted.map(word => '«' + word + '»').join(', ') + ')' : '');
          });
          groupSection.append(el('p', 'Отмечено автоматически: ' + reasons.join('; ') + '. Проверьте и сохраните.', 'group-note'));
        }
        const chips = el('div', null, 'group-chips');
        for (const name of productGroups) {
          const label = el('label', null, suggested.has(name) ? 'group-chip suggested' : 'group-chip');
          const checkbox = el('input'); checkbox.type = 'checkbox';
          checkbox.checked = cache.groups.some(item => item.value === name);
          checkbox.addEventListener('change', () => {
            if (checkbox.checked) cache.groups.push({item_id: crypto.randomUUID(), value: name});
            else cache.groups = cache.groups.filter(item => item.value !== name);
            cache.dirty = true;
          });
          label.append(checkbox, el('span', name)); chips.append(label);
        }
        groupSection.append(chips);
      } else {
        // The list is read once per opened task; a failed read can be repeated here without reopening it.
        groupSection.append(el('p', 'Справочник товарных групп не загрузился.', 'warning'));
        groupSection.append(button('Загрузить заново', async () => {
          const catalog = await api('/product-groups').catch(() => null);
          if (!catalog) { notify('Справочник товарных групп по-прежнему недоступен'); return; }
          productGroups = catalog.items ?? null; productGroupWords = catalog.keywords ?? {};
          render();
        }, 'button-secondary'));
      }
      form.append(groupSection);
    };
    // Groups follow the price and terms: they come from the same purpose and must not hide below the rare fields.
    buildGroups();
    const invoiceBox = group('Счёт', ['invoice.number', 'invoice.amount'], 'grid');
    invoiceBox.hidden = cache.kind !== 'invoice';
    group('Текст для клиента', ['client_text']);
    const extraKeys = ['terms.payment_purpose', 'terms.delivery_days_min', 'terms.delivery_days_max', 'terms.delivery_day_type',
      'terms.restrictions', 'terms.conditions', 'terms.amount', 'terms.minimum', 'terms.currency'];
    const extraInvoiceKeys = ['invoice.date', 'invoice.due_date', 'invoice.currency', 'invoice.subject', 'invoice.vat', 'invoice.description'];
    // Rarely used fields stay closed unless they already hold a value, so nothing filled is ever hidden.
    const extra = el('details', null, 'form-extra');
    extra.open = [...extraKeys, ...extraInvoiceKeys].some(key => String(cache.values[key] ?? '').trim());
    extra.append(el('summary', 'Дополнительные поля'));
    const extraGrid = el('div', null, 'form-group grid');
    for (const key of extraKeys) extraGrid.append(makeRow(key));
    const extraInvoice = el('div', null, 'form-group grid');
    for (const key of extraInvoiceKeys) extraInvoice.append(makeRow(key));
    extraInvoice.hidden = cache.kind !== 'invoice';
    extra.append(extraGrid, extraInvoice);
    form.append(extra);
    syncKind = () => { invoiceBox.hidden = kind.value !== 'invoice'; extraInvoice.hidden = kind.value !== 'invoice'; };
    const save = el('button', 'Сохранить изменения', 'primary'); save.type = 'submit'; form.append(save);
    // Saves the form; true when saved or nothing was left to save, false when the service refused.
    const performSave = async () => {
      if (save.disabled) return false;
      const changes = {};
      const rateFields = new Set(['terms.source_rate','terms.final_rate','terms.markup_pp']);
      const decimal = new Set(['terms.source_rate','terms.final_rate','terms.markup_pp','terms.amount','terms.minimum','terms.delivery_days_min','terms.delivery_days_max','invoice.amount']);
      for (const [key] of fields) {
        let value = cache.values[key] || null;
        if (rateFields.has(key) && value != null) value = value.trim() || null;
        if (decimal.has(key) && value != null) value = value.replace(',', '.');
        const original = getValue(position, key) || null;
        const alreadyCleared = (position.card.provenance || []).some(item => item.field === key && item.value === null && item.source?.type === 'user');
        if (value === original && !(value === null && cache.rateClears[key] && !alreadyCleared)) continue;
        if (key === 'client_text') changes.client_text = value;
        else {
          const [group, field] = key.split('.');
          (changes[group] ||= {})[field] = value;
        }
      }
      if (cache.kind !== (position.card.kind || '')) changes.kind = cache.kind || null;
      if (cache.requestType !== requestTypeOf(position)) changes.request_type = cache.requestType;
      const initialGroups = (position.card.group_items || []).map(item => item.item_id).sort();
      const currentGroups = cache.groups.map(item => item.item_id).sort();
      if (JSON.stringify(initialGroups) !== JSON.stringify(currentGroups)) {
        (changes.terms ||= {}).groups = cache.groups.map(item => item.value);
        changes.group_items = cache.groups.map(item => ({...item}));
      }
      if (!Object.keys(changes).length) {
        cache.dirty = false; notify('Изменений нет');
        if (!missingRequired(cache).length) { formClosed.add(position.position_id); render(); }
        return true;
      }
      if (Object.keys(changes).some(key => key !== 'client_text')) changes.provenance = Object.values(cache.claims).filter(claim => { const [group, field] = claim.name.split('.'); return changes[group]?.[field] === claim.value; });
      if (changes.invoice) {
        // The server requires a reason for linking an invoice; it is an audit note, not a question for the operator.
        changes.invoice.link_reason = position.card.invoice?.link_reason || 'Счёт указан оператором при ручном вводе';
      }
      const submittedForm = formKey(cache);
      const submittedClears = {...cache.rateClears};
      const submittedTask = task.id, submittedRevision = cache.revision, expectedGeneration = generation + 1;
      save.disabled = true;
      try {
        const response = await submit(positionPath(position), { expected_revision: submittedRevision, changes, reason: 'Уточнение оператора' }, 'PATCH');
        const current = task?.id === submittedTask && generation === expectedGeneration && draftValues.get(position.position_id) === cache && cache.revision === submittedRevision;
        const changedDuringSave = submittedForm !== formKey(cache);
        if (current) for (const [key, sequence] of Object.entries(submittedClears)) if (cache.rateClears[key] === sequence) delete cache.rateClears[key];
        if (current && !changedDuringSave) draftValues.delete(position.position_id);
        else if (current && response.draft?.position_id === position.position_id && response.draft.revision) { cache.revision = response.draft.revision; cache.initial = submittedForm; }
        // Saved completely: the form folds into a short summary (it stays open while a required field is empty).
        if (!changedDuringSave && !missingRequired(cache).length) formClosed.add(position.position_id);
        await refresh();
        await ensureBankDecision(position.position_id);
        notify(changedDuringSave ? 'Сохранена прежняя версия формы; новые изменения ещё не сохранены.' : 'Изменения сохранены');
        return !changedDuringSave;
      } catch (error) { notify(error); return false; }
      finally { if (save.isConnected) save.disabled = false; }
    };
    form.addEventListener('submit', event => { event.preventDefault(); return performSave(); });
    saveForm = performSave;
    container.append(form);
  };

  // A mismatch is information, not a stop: the decision is recorded automatically when the form is saved.
  const bankReview = (position, container) => {
    const bank = position.card.bank;
    if (!bank || !['invalid','unsupported'].includes(bank.check)) return;
    const panel = el('section', null, 'bank-review');
    panel.append(el('p', (bank.check === 'invalid' ? 'Ключ счёта не совпадает.' : 'Тип счёта не поддерживается проверкой ключа.') + ' БИК: ' + bank.bik + ' · счёт: ' + bank.account + '. Запись не блокируется: проверьте номер по документу. Проверка не подтверждает принадлежность или существование счёта.'));
    if (bank.decision) panel.append(el('p', 'Записано для сервера: ' + bank.decision.reason, 'muted'));
    container.append(panel);
  };
  // After a save, an account with a mismatching key gets its automatic decision, so the position can go on to the record.
  const ensureBankDecision = async positionId => {
    const current = detail.positions.find(item => item.position_id === positionId);
    const decision = automaticBankDecision(current?.card.bank);
    if (!decision) return;
    await submit(positionPath(current), {expected_revision: current.revision, changes: {bank: {decision}, provenance: []}, reason: decision.reason}, 'PATCH');
    await refresh();
  };

  // ---- Sending: everything the server needs besides the form is filled in by the send itself. ----
  // Each step is an ordinary, separately checked local operation recorded in history with this reason.
  const AUTO_REASON = 'Подтверждено оператором при отправке';
  const currentPosition = id => detail.positions.find(item => item.position_id === id);
  // The task's files, each with the message that carries it.
  const taskFiles = () => {
    const result = new Map();
    for (const source of task.message_versions) for (const file of materials.find(m => m.source_version_id === source)?.attachments || []) {
      if (task.file_versions.includes(file.version_id)) result.set(file.version_id, {source, file});
    }
    return result;
  };
  // Links the messages the values came from (and, in a task with one request, every selected message and file).
  // The message that gave most values is the primary one. Earlier decisions of the operator are kept as they are.
  const autoLinks = async positionId => {
    const position = currentPosition(positionId);
    if (!position) return;
    const mine = detail.links.filter(link => link.position_id === positionId);
    const decided = (source, file) => mine.find(link => link.source_version_id === source && link.attachment_version_id === file);
    const files = taskFiles();
    const wantedSources = new Set(), wantedFiles = new Set(), weight = new Map();
    for (const evidence of position.card.provenance || []) {
      const source = evidence.source || {};
      if (source.type === 'message' && source.local_source_version_id) {
        wantedSources.add(source.local_source_version_id);
        weight.set(source.local_source_version_id, (weight.get(source.local_source_version_id) || 0) + 1);
      }
      if (source.type === 'file' && source.local_attachment_version_id) wantedFiles.add(source.local_attachment_version_id);
    }
    for (const hint of detail.link_candidates || []) {
      if (hint.position_id !== positionId) continue;
      if (hint.attachment_version_id) wantedFiles.add(hint.attachment_version_id); else wantedSources.add(hint.source_version_id);
    }
    if (detail.positions.length === 1) {
      for (const source of task.message_versions) wantedSources.add(source);
      for (const id of files.keys()) wantedFiles.add(id);
    }
    for (const id of [...wantedFiles]) {
      if (files.has(id)) wantedSources.add(files.get(id).source); else wantedFiles.delete(id);
    }
    const confirmedSource = source => decided(source, null)?.decision === 'confirm';
    let primary = null;
    if (!mine.some(link => !link.attachment_version_id && link.decision === 'confirm' && link.role === 'primary')) {
      const pool = task.message_versions.filter(source => confirmedSource(source) || wantedSources.has(source) && !decided(source, null));
      primary = [...pool].sort((a, b) => (weight.get(b) || 0) - (weight.get(a) || 0))[0] || null;
    }
    const changes = [];
    const change = (existing, source, file, role) => ({
      link_id: existing?.link_id || null, expected_link_revision: existing?.revision || null,
      position_id: positionId, source_version_id: source, attachment_version_id: file,
      action: 'confirm', basis: 'user', reason: AUTO_REASON, role,
    });
    for (const source of task.message_versions) {
      const existing = decided(source, null);
      if (existing) {
        if (source === primary && existing.decision === 'confirm') changes.push(change(existing, source, null, 'primary'));
        continue;
      }
      if (wantedSources.has(source)) changes.push(change(null, source, null, source === primary ? 'primary' : 'supporting'));
    }
    for (const [id, {source}] of files) {
      if (!wantedFiles.has(id) || decided(source, id)) continue;
      // A file needs its message among the confirmed sources.
      if (!confirmedSource(source) && !changes.some(item => item.source_version_id === source && !item.attachment_version_id)) continue;
      changes.push(change(null, source, id, position.card.kind === 'invoice' ? 'invoice' : 'company'));
    }
    if (!changes.length) return;
    const revision = task.revision;
    const preview = await submit(path() + '/links/preview', {expected_revision: revision, changes});
    await submit(path() + '/links/apply', {expected_revision: revision, preview_id: preview.preview_id, preview_hash: preview.preview_hash});
    await refresh();
  };
  // A linked file is attached to the card unless the operator has already decided about it.
  const autoAttach = async positionId => {
    for (const link of detail.links.filter(x => x.position_id === positionId && x.attachment_version_id && x.decision === 'confirm')) {
      const file = materials.flatMap(m => m.attachments || []).find(f => f.version_id === link.attachment_version_id);
      if (!file || file.uses?.some(use => use.position_id === positionId)) continue;
      await submit(path() + '/files/' + encodeURIComponent(link.attachment_version_id) + '/attachment', {position_id: positionId, expected_revision: task.revision, action: 'select'});
      await refresh();
    }
  };
  const companyLabel = item => [item.name || 'Без названия', item.inn && 'ИНН ' + item.inn, item.kpp && 'КПП ' + item.kpp, item.ogrn && 'ОГРН ' + item.ogrn].filter(Boolean).join(' · ');
  // The server keeps one company per identity: an existing one is used only with exactly the same details.
  const useCompany = async (positionId, item) => {
    const position = currentPosition(positionId);
    const company = {existing_id: item.company_id, expected_version: item.company_revision};
    for (const field of ['name', 'inn', 'kpp', 'ogrn']) if (item[field] && item[field] !== position.company_identity[field]) company[field] = item[field];
    await submit(positionPath(position), {expected_revision: position.revision, changes: {company, provenance: []}, reason: 'Компания приложения выбрана оператором при отправке'}, 'PATCH');
    draftValues.delete(positionId);
    await refresh();
  };
  const createCompany = async (positionId, reason) => {
    const position = currentPosition(positionId);
    await submit(positionPath(position), {expected_revision: position.revision, changes: {company: {existing_id: null, expected_version: null}, provenance: []}, reason}, 'PATCH');
    await refresh();
  };
  const resolveCompany = async positionId => {
    const position = currentPosition(positionId);
    const items = [];
    try {
      let cursor = null; const seen = new Set();
      do {
        const response = await api(positionPath(position) + '/existing-companies', {method: 'POST', body: {expected_revision: position.revision, cursor, limit: 100}});
        items.push(...response.items); cursor = response.next_cursor;
        if (cursor && seen.has(cursor)) throw new Error('cursor');
        if (cursor) seen.add(cursor);
      } while (cursor);
    } catch {
      return {question: {text: 'Не удалось проверить, есть ли эта компания в приложении. Повторите или создайте новую (если она уже есть в приложении, появится дубль).',
        options: [{label: 'Повторить', run: async () => {}}, {label: 'Создать новую компанию', run: () => createCompany(positionId, 'Создать новую компанию: поиск в приложении недоступен, решение оператора при отправке')}]}};
    }
    if (!items.length) { await createCompany(positionId, 'Новая компания: в приложении не найдена при отправке'); return true; }
    const identity = position.company_identity;
    const same = item => ['name', 'inn', 'kpp', 'ogrn'].every(field => !identity[field] || !item[field] || identity[field] === item[field]);
    if (items.length === 1 && same(items[0])) {
      const item = items[0];
      const company = {existing_id: item.company_id, expected_version: item.company_revision};
      for (const field of ['name', 'inn', 'kpp', 'ogrn']) if (!identity[field] && item[field]) company[field] = item[field];
      await submit(positionPath(position), {expected_revision: position.revision, changes: {company, provenance: []}, reason: 'Единственное совпадение в приложении, выбрано при отправке'}, 'PATCH');
      draftValues.delete(positionId);
      await refresh();
      return true;
    }
    return {question: {
      text: items.length === 1 ? 'В приложении уже есть компания с этим ИНН, но реквизиты отличаются. Использовать её (реквизиты заявки примут её значения) или создать новую?'
        : 'В приложении найдено несколько подходящих компаний. Выберите нужную или создайте новую.',
      options: [...items.slice(0, 10).map(item => ({label: 'Использовать: ' + companyLabel(item), run: () => useCompany(positionId, item)})),
        {label: 'Создать новую компанию', run: () => createCompany(positionId, 'Создать новую компанию: выбор оператора при отправке')}],
    }};
  };
  // Called by the confirmation window with what the service still finds missing; true when something was fixed.
  const resolveForSend = positionId => {
    const tried = new Set();
    return async (blocking, warnings) => {
      if (blocking.some(issue => issue.code === 'company_resolution_required')) return resolveCompany(positionId);
      const position = currentPosition(positionId);
      if (!blocking.length && warnings.some(issue => issue.code === 'dadata_stale') && !tried.has('dadata') && position?.company_identity?.inn) {
        tried.add('dadata');
        try { await submit(positionPath(position) + '/company-check', {expected_revision: position.revision}); await refresh(); return true; }
        catch { return false; }
      }
      return false;
    };
  };
  // Where a remaining problem is fixed: the confirmation window offers to go there.
  const sectionFor = code => ({missing_inn: 'form', missing_company: 'form', invalid_rates: 'form', source_link_required: 'links',
    prior_card_review_required: 'prior', company_resolution_required: 'company'})[code] || (String(code).startsWith('bank') ? 'form' : null);
  const openSection = name => {
    fullScreen = true;
    if (name === 'form' && active) formClosed.delete(active);
    render();
    const target = {links: 'details.links-panel', company: 'details.company-panel', prior: 'details.prior-cards', form: '.card-form'}[name];
    const node = target && element.querySelector?.(target);
    if (!node) return;
    if (node.tagName?.toLowerCase() === 'details') node.open = true;
    node.scrollIntoView?.({block: 'start', behavior: 'smooth'});
  };
  const sendToServer = async positionId => {
    const cache = draftValues.get(positionId);
    const missing = cache ? missingRequired(cache).map(fieldName) : [];
    if (missing.length) { formClosed.delete(positionId); render(); notify('Заполните обязательные поля: ' + missing.join(', ') + '.'); return; }
    if (cache?.dirty && saveForm) {
      if (!await saveForm()) return;
    }
    await ensureBankDecision(positionId);
    await autoLinks(positionId);
    await autoAttach(positionId);
    await onPrepare(task, [positionId], materials, {currentTask: () => task, resolve: resolveForSend(positionId), sectionFor, goto: openSection});
  };

  // The audit list of everything the model recognised: one line per value, the source text is shown once elsewhere.
  const evidencePanel = (position, container) => {
    const panel = el('details', null, 'candidates');
    const claims = position.raw_claims || [];
    panel.append(el('summary', 'Все распознанные значения' + (claims.length ? ' (' + claims.length + ')' : '')));
    if (!claims.length) panel.append(el('p', 'Предложенных значений пока нет.'));
    for (const claim of claims) {
      const field = fields.find(([name]) => name === claim.name);
      const line = el('div', null, 'candidate');
      const source = claim.source_type === 'file' ? 'файл' : claim.source_type === 'message' ? 'сообщение' : claim.source_type === 'user' ? 'уточнение' : 'источник неизвестен';
      line.append(el('span', (field?.[1] || claim.name) + ': ' + (claim.value ?? 'не указано') + ' · ' + source + (claim.page ? ', стр. ' + claim.page : '') + (claim.uncertain ? ' · требует уточнения' : '')));
      if (claim.excerpt) line.append(el('small', 'Фрагмент: ' + claim.excerpt));
      if (claim.source_type === 'file') {
        const file = materials.flatMap(m => m.attachments || []).find(f => f.version_id === claim.reference_id);
        if (file?.received === 'saved') {
          const link = el('a', 'Открыть ' + (file.name || 'файл') + (claim.page ? ', страница ' + claim.page : ''));
          link.href = '/local/v1/files/' + encodeURIComponent(file.id) + '/preview?version_id=' + encodeURIComponent(file.version_id) + (claim.page ? '#page=' + encodeURIComponent(claim.page) : '');
          link.target = '_blank'; link.rel = 'noopener noreferrer'; line.append(link);
        }
      }
      if (field && claim.value != null) line.append(button('Внести в форму', async () => {
        const cache = getInputs(position); cache.values[field[0]] = claim.value; delete cache.prefill?.[field[0]];
        if (field[0] === 'terms.final_rate') { cache.automaticFinal = false; cache.finalCleared = false; }
        if (['message','file'].includes(claim.source_type) && !['company.kpp','company.ogrn'].includes(field[0])) cache.claims[field[0]] = claim; else delete cache.claims[field[0]];
        cache.dirty = true;
        render();
      }));
      panel.append(line);
    }
    container.append(panel);
  };

  const linkStatus = existing => {
    const select = el('select');
    select.setAttribute('aria-label', 'Состояние невыбранной связи');
    for (const [value, label] of [['none','Не выбрана'],['reject','Отклонить'],['unknown','Не знаю']]) {
      const option = el('option', label); option.value = value; select.append(option);
    }
    select.value = existing?.decision === 'reject' || existing?.decision === 'unknown' ? existing.decision : 'none';
    return select;
  };
  const linksPanel = (position, container) => {
    const panel = el('details', null, 'links-panel');
    panel.append(el('summary', 'Сообщения и файлы заявки'));
    panel.append(el('p', 'При отправке связи заполняются сами: сообщения, из которых взяты значения, и выбранные файлы. Измените их здесь, только если заявка относится не ко всем сообщениям.', 'muted'));
    if (detail.link_candidates_truncated) panel.append(el('p', 'Показана только часть подсказок о связях. Проверьте все сообщения и файлы вручную.', 'warning'));
    if (detail.source_changed) panel.append(el('p', 'Исходные материалы изменились или недоступны. Подсказки и решения о связях относятся к выбранным версиям; проверьте их после обновления.', 'warning'));
    const choices = [];
    const selected = (source, file) => detail.links.find(x => x.position_id === position.position_id && x.source_version_id === source && x.attachment_version_id === file);
    const hint = (source, file, existing) => {
      const candidate = (detail.link_candidates || []).find(x => x.position_id === position.position_id && x.source_version_id === source && x.attachment_version_id === file);
      if (!candidate) return null;
      const origin = candidate.origin === 'model' ? 'Предложение модели' : 'Кандидат, происхождение неизвестно';
      const basis = candidate.reason ? 'Основание: ' + candidate.reason : 'Основание неизвестно';
      const decision = existing ? ' · Есть решение оператора для этой версии' : ' · Требует решения оператора';
      return el('span', origin + ' · ' + basis + decision, 'link-hint');
    };
    for (const source of task.message_versions) {
      const item = materials.find(x => x.source_version_id === source);
      const existing = selected(source, null);
      const label = el('label', null, 'link-choice');
      const checkbox = el('input'); checkbox.type = 'checkbox'; checkbox.checked = existing?.decision === 'confirm';
      label.append(checkbox, el('span', item?.text || item?.author || 'Сообщение'));
      const role = el('select');
      for (const [value, name] of [['primary','Основное'],['supporting','Дополнительное']]) { const option = el('option', name); option.value = value; role.append(option); }
      role.value = existing?.role || (choices.length ? 'supporting' : 'primary');
      const mode = linkStatus(existing);
      label.append(role, mode); const sourceHint = hint(source, null, existing); if (sourceHint) label.append(sourceHint); panel.append(label);
      choices.push({checkbox, role, mode, source, file: null, existing});
      for (const file of item?.attachments || []) {
        if (!task.file_versions.includes(file.version_id)) continue;
        const previous = selected(source, file.version_id);
        const fileLabel = el('label', null, 'link-choice');
        const flag = el('input'); flag.type = 'checkbox'; flag.checked = previous?.decision === 'confirm';
        const fileRole = el('select');
        for (const [value, name] of [['company','Документ компании'],['invoice','Документ счёта'],['supporting','Дополнительный']]) { const option = el('option', name); option.value = value; fileRole.append(option); }
        fileRole.value = previous?.role || (position.card.kind === 'invoice' ? 'invoice' : 'company');
        const mode = linkStatus(previous);
        fileLabel.append(flag, el('span', file.name || 'Файл'), fileRole, mode); const fileHint = hint(source, file.version_id, previous); if (fileHint) fileLabel.append(fileHint); panel.append(fileLabel);
        choices.push({checkbox: flag, role: fileRole, mode, source, file: file.version_id, existing: previous});
      }
    }
    panel.append(button('Сохранить связи', async () => {
      const changes = [];
      for (const choice of choices) {
        const desired = choice.checkbox.checked ? 'confirm' : choice.mode.value;
        const previous = choice.existing?.decision || 'none';
        if (desired === previous && (desired === 'none' || choice.existing.role === choice.role.value)) continue;
        if (desired === 'none' && !choice.existing) continue;
        const action = desired === 'none' ? 'unlink' : desired;
        changes.push({
          link_id: choice.existing?.link_id || null,
          expected_link_revision: choice.existing?.revision || null,
          position_id: position.position_id,
          source_version_id: choice.source,
          attachment_version_id: choice.file,
          action,
          basis: 'user', reason: action === 'unlink' ? 'Связь снята оператором' : action === 'reject' ? 'Связь отклонена оператором' : null,
          role: choice.role.value,
        });
      }
      if (!changes.length) { notify('Связи не изменились'); return; }
      const revision = task.revision;
      const preview = await submit(path() + '/links/preview', { expected_revision: revision, changes });
      panel.querySelector('.link-preview')?.remove();
      const review = el('section', null, 'link-preview');
      review.append(el('h4', 'Проверьте изменения связей'));
      for (const change of changes) {
        const message = materials.find(item => item.source_version_id === change.source_version_id);
        const file = message?.attachments?.find(item => item.version_id === change.attachment_version_id);
        const label = file?.name || message?.text || message?.author || 'Сообщение';
        const outcome = {confirm:'Подтвердить',unlink:'Снять',reject:'Отклонить',unknown:'Не знаю'}[change.action];
        review.append(el('p', outcome + ' · ' + label + ' · ' + change.role));
      }
      review.append(button('Подтвердить связи', async () => {
        await submit(path() + '/links/apply', { expected_revision: revision, preview_id: preview.preview_id, preview_hash: preview.preview_hash });
        review.remove();
        await refresh();
        notify('Связи сохранены');
      }, 'primary'));
      review.append(button('Отменить изменения связей', async () => { review.remove(); }));
      panel.append(review);
    }));
    for (const link of detail.links.filter(x => x.position_id === position.position_id && x.attachment_version_id && x.decision === 'confirm')) {
      const row = el('div', null, 'file-actions');
      const file = materials.flatMap(m => m.attachments || []).find(f => f.version_id === link.attachment_version_id);
      const use = file?.uses?.find(u => u.position_id === position.position_id);
      row.append(el('span', (file?.name || 'Файл') + ' · ' + (use?.attachment === 'selected' ? 'прикрепляется к карточке' : use ? 'не прикрепляется' : 'прикрепится при отправке')));
      row.append(button('Прикрепить к карточке', async () => {
        await submit(path() + '/files/' + encodeURIComponent(link.attachment_version_id) + '/attachment', {position_id: position.position_id, expected_revision: task.revision, action: 'select'});
        await refresh();
      }));
      row.append(button('Не прикреплять', async () => {
        await submit(path() + '/files/' + encodeURIComponent(link.attachment_version_id) + '/attachment', {position_id: position.position_id, expected_revision: task.revision, action: 'deselect'});
        await refresh();
      }));
      panel.append(row);
    }
    container.append(panel);
  };

  const companyPanel = (position, container) => {
    const panel = el('details', null, 'company-panel');
    panel.append(el('summary', 'Компания в приложении и DaData'));
    panel.append(el('p', 'При отправке компания выбирается сама: новая, если в приложении её нет, или единственное совпадение по ИНН. Спросим, только если совпадений несколько.', 'muted'));
    const companyInfo = (identity, target) => {
      const result = el('div', null, 'company-details-result');
      const status = el('p', null, 'company-details-status');
      let sequence = 0;
      const show = (response, storedAt) => {
        if (response.state !== 'ok') {
          const messages = {authentication:'не настроен ключ DaData', forbidden:'нет доступа',
            rate_limited:'превышен лимит запросов', timeout:'превышено время ожидания',
            network:'сервис недоступен', upstream:'ошибка сервиса', invalid_response:'ошибка ответа сервиса',
            result_too_large:'ответ слишком большой. Уточните КПП филиала и повторите запрос'};
          const message = response.state === 'not_found' ? 'Сведения не найдены.'
            : 'Не удалось получить сведения DaData: ' + (messages[response.error_code] || 'ошибка сервиса') + '.';
          status.textContent = message;
          if (response.possibly_truncated) result.append(el('p', 'Список филиалов может быть неполным. Уточните КПП и повторите запрос.', 'warning'));
          return;
        }
        status.textContent = '';
        const details = el('details', null, 'company-details');
        details.open = true;
        const checkedAt = new Date(response.checked_at);
        const checkedLabel = Number.isNaN(checkedAt.getTime()) ? response.checked_at : checkedAt.toLocaleString('ru-RU');
        details.append(el('summary', 'Сведения DaData · получены ' + checkedLabel));
        if (storedAt) {
          const savedAt = new Date(storedAt);
          const savedLabel = Number.isNaN(savedAt.getTime()) ? storedAt : savedAt.toLocaleString('ru-RU');
          details.append(el('p', 'Сохранённые сведения · сохранены ' + savedLabel, 'company-details-meta'));
        } else {
          details.append(el('p', 'Сведения получены из DaData', 'company-details-meta'));
        }
        if (response.possibly_truncated) details.append(el('p', 'Список филиалов может быть неполным. Уточните КПП и повторите запрос.', 'warning'));
        for (const candidate of response.candidates) {
          const branch = {MAIN:'Головная организация', BRANCH:'Филиал'}[candidate.data.branch_type];
          const card = el('details', null, 'company-details-candidate');
          card.open = response.candidates.length === 1;
          card.append(el('summary', [candidate.name || 'Организация', branch, candidate.inn, candidate.kpp].filter(Boolean).join(' · ')));
          card.append(renderCompanyData(candidate.data, candidate.provider_fields));
          details.append(card);
        }
        result.append(details);
      };
      const load = async update => {
        if (!identity.inn && !identity.ogrn) {
          notify('Для сведений DaData укажите ИНН или ОГРН');
          return;
        }
        const requestSequence = ++sequence;
        const requestGeneration = generation;
        const requestTask = task.id;
        const ids = {inn:identity.inn || null, kpp:identity.kpp || null, ogrn:identity.ogrn || null};
        status.textContent = update ? 'Обновляем сведения DaData…' : 'Открываем сохранённые сведения…';
        let response;
        try {
          response = await api(positionPath(position) + '/company-details' + (update ? '' : '/saved'), {
            method:'POST', body:{expected_revision:position.revision, identifiers:ids},
          });
        } catch (error) {
          if (requestSequence === sequence && result.isConnected && task?.id === requestTask && generation === requestGeneration) {
            status.textContent = update ? 'Не удалось обновить сведения DaData. Повторите запрос.' : 'Не удалось открыть сохранённые сведения.';
          }
          return;
        }
        if (requestSequence !== sequence || !result.isConnected || task?.id !== requestTask || generation !== requestGeneration) return;
        if (!update && !response.items.length) {
          result.replaceChildren();
          status.textContent = 'Сохранённых сведений нет. Получите их из DaData.';
          return;
        }
        if (update && response.state !== 'ok' && result.children.length) {
          const messages = {authentication:'не настроен ключ DaData', forbidden:'нет доступа',
            rate_limited:'превышен лимит запросов', timeout:'превышено время ожидания',
            network:'сервис недоступен', upstream:'ошибка сервиса', invalid_response:'ошибка ответа сервиса',
            result_too_large:'ответ слишком большой. Уточните КПП филиала и повторите запрос'};
          status.textContent = response.state === 'not_found' ? 'Сведения не найдены. Ранее сохранённые данные остаются на экране.'
            : 'Не удалось обновить сведения DaData: ' + (messages[response.error_code] || 'ошибка сервиса') + '. Ранее сохранённые данные остаются на экране.';
          if (response.possibly_truncated) status.textContent += ' Список филиалов может быть неполным. Уточните КПП и повторите запрос.';
          return;
        }
        if (update && response.state === 'ok') {
          try {
            const saved = await api(positionPath(position) + '/company-details/saved', {
              method:'POST', body:{expected_revision:position.revision, identifiers:ids},
            });
            if (requestSequence !== sequence || !result.isConnected || task?.id !== requestTask || generation !== requestGeneration) return;
            result.replaceChildren();
            if (saved.items.length) {
              for (const item of saved.items) show(item.snapshot, item.stored_at);
              status.textContent = response.possibly_truncated
                ? 'Получен неполный ответ. Показаны сохранённые сведения.'
                : 'Показаны сохранённые сведения.';
            } else {
              show(response, null);
              status.textContent = 'Сведения получены, сохранённой записи нет.';
            }
          } catch (error) {
            if (requestSequence === sequence && result.isConnected && task?.id === requestTask && generation === requestGeneration) {
              status.textContent = 'Сведения получены, но прочитать сохранённую запись не удалось.';
            }
          }
          return;
        }
        result.replaceChildren();
        if (update) show(response, null);
        else for (const item of response.items) show(item.snapshot, item.stored_at);
      };
      target.append(button('Сведения DaData', () => load(false)),
        button('Обновить из DaData', () => load(true)), status, result);
    };
    const assessment = position.dadata_assessment;
    const statuses = {match:'совпадение',mismatch:'расхождение',ambiguous:'неоднозначно',not_found:'не найдено',unavailable:'недоступно',error:'ошибка',pending:'ожидается'};
    const freshness = {current:'актуальна',stale:'устарела',unknown:'неизвестна',not_applicable:'нет оценки'};
    panel.append(el('p', assessment ? 'DaData: ' + (statuses[assessment.status] || 'ошибка контракта') + ' · ' + (assessment.checked_at || 'дата неизвестна') + ' · актуальность: ' + (freshness[position.dadata_assessment_freshness] || 'ошибка контракта') : 'DaData: не проверено'));
    if (assessment?.status === 'not_found') panel.append(el('p', 'Отсутствие результата не доказывает отсутствие компании.'));
    if (assessment?.candidates?.length) {
      for (const candidate of assessment.candidates) {
        const item = el('div', null, 'company-result');
        item.append(el('p', [candidate.name, candidate.inn, candidate.kpp, candidate.ogrn].filter(Boolean).join(' · ')));
        companyInfo(candidate, item);
        panel.append(item);
      }
    }
    panel.append(el('p', 'Проверка передаёт ИНН и другие указанные реквизиты через сервер в DaData.'));
    panel.append(button('Проверить через DaData', async () => {
      await submit(positionPath(position) + '/company-check', {expected_revision: position.revision});
      await refresh();
    }));
    companyInfo(position.company_identity, panel);
    const search = el('input');
    search.placeholder = 'ИНН, ОГРН / ОГРНИП или название';
    search.value = position.company_identity.inn || position.company_identity.ogrn || position.company_identity.name || '';
    const suggestions = el('div');
    const searchGuard = suggestSearchGuard();
    search.addEventListener('input', () => { searchGuard.invalidate(); suggestions.replaceChildren(); });
    panel.append(search, button('Найти в DaData', async () => {
      if (!search.value.trim()) { notify('Введите ИНН, ОГРН / ОГРНИП или название'); return; }
      const query = search.value.trim();
      const current = searchGuard.start(query);
      suggestions.replaceChildren();
      let response;
      try {
        response = await api(positionPath(position) + '/company-suggest', {method:'POST', body:{expected_revision:position.revision, query}});
      } catch (error) {
        if (!current(search.value)) return;
        throw error;
      }
      if (!current(search.value)) return;
      suggestions.replaceChildren();
      if (response.state !== 'ok') {
        suggestions.append(el('p', response.state === 'not_found' ? 'Компании не найдены' : 'Поиск DaData недоступен: ' + (response.error_code || response.state)));
        return;
      }
      for (const candidate of response.candidates) {
        const row = el('div', null, 'company-result');
        row.append(el('span', [candidate.name || 'Без названия', candidate.inn, candidate.kpp, candidate.ogrn].filter(Boolean).join(' · ')));
        companyInfo(candidate, row);
        const selection = suggestSelection(position.company_identity, candidate);
        if (selection.nameDiff) row.append(el('p', 'Название отличается от указанного в форме; прежнее название сохранится. Сверьте его вручную.'));
        row.append(button('Выбрать реквизиты', async () => {
          if (draftValues.get(position.position_id)?.dirty) { notify('Сначала сохраните изменения формы'); return; }
          if (selection.conflict) { notify('Реквизиты различаются: «' + ({inn:'ИНН',kpp:'КПП',ogrn:'ОГРН'}[selection.conflict]) + '». Сверьте и исправьте поле вручную в форме.'); return; }
          const company = selection.company;
          if (!Object.keys(company).length) { notify('Новых реквизитов для заполнения нет'); return; }
          await submit(positionPath(position), {expected_revision:position.revision,changes:{company,provenance:[]},reason:'Реквизиты выбраны оператором из DaData'}, 'PATCH');
          draftValues.delete(position.position_id);
          await refresh();
          notify(selection.nameDiff ? 'Реквизиты добавлены, прежнее название сохранено. Сверьте название и выполните проверку компании.' : 'Реквизиты добавлены; выполните отдельную сверку компании');
        }));
        suggestions.append(row);
      }
    }), suggestions);
    panel.append(button('Создать новую компанию', async () => {
      await submit(positionPath(position), { expected_revision: position.revision,
        changes: {company: {existing_id: null, expected_version: null}, provenance: []}, reason: 'Создать новую компанию' }, 'PATCH');
      await refresh();
      notify('Выбрано создание новой компании');
    }));
    const results = el('div');
    panel.append(button('Найти в приложении', async () => {
      let cursor = null; const items = []; const seen = new Set();
      do {
        const response = await api(positionPath(position) + '/existing-companies', {method:'POST', body:{expected_revision:position.revision,cursor,limit:100}});
        items.push(...response.items); cursor = response.next_cursor;
        if (cursor && seen.has(cursor)) throw new Error('Не удалось прочитать все страницы компаний');
        if (cursor) seen.add(cursor);
      } while (cursor);
      results.replaceChildren();
      if (!items.length) results.append(el('p', 'Совпадений не найдено'));
      for (const item of items) {
        const row = el('div', null, 'company-result');
        row.append(el('span', [item.name || 'Без названия', item.inn, item.kpp, item.ogrn].filter(Boolean).join(' · ')));
        row.append(button('Выбрать', async () => {
          if (draftValues.get(position.position_id)?.dirty) {
            notify('Сначала сохраните изменения формы');
            return;
          }
          const company = {existing_id:item.company_id, expected_version:item.company_revision};
          for (const field of ['name','inn','kpp','ogrn']) {
            const current = position.company_identity[field];
            const candidate = item[field];
            if (current && candidate && current !== candidate) {
              notify('Выбранная компания отличается по полю «' + ({name:'название',inn:'ИНН',kpp:'КПП',ogrn:'ОГРН'}[field]) + '». Сверьте данные в форме.');
              return;
            }
            if (!current && candidate) company[field] = candidate;
          }
          await submit(positionPath(position), {expected_revision:position.revision, changes:{company,provenance:[]},reason:'Выбрана оператором'}, 'PATCH');
          draftValues.delete(position.position_id);
          await refresh();
        }));
        results.append(row);
      }
    }));
    panel.append(results);
    container.append(panel);
  };
  const priorCards = (position, container) => {
    const panel = el('details', null, 'prior-cards');
    const decide = async body => {
      try { await submit(positionPath(position) + '/prior-cards/decision', body); }
      catch (error) {
        if (error.status === 409) { await refresh(); notify('Данные изменились. Проверьте карточку и повторите решение; причина сохранена.'); return false; }
        throw error;
      }
      await refresh(); return true;
    };
    panel.append(el('summary', 'Сопоставить с прежней карточкой'));
    if (position.prior_card_review_required) {
      panel.open = true;
      const reason = {context_changed:'изменился контекст',reopened:'проверка открыта снова',lost_position_id:'черновик восстановлен после утраты UUID'};
      panel.append(el('p', 'Требуется решение по прежней карточке: ' + (reason[position.prior_card_review_reason] || 'проверьте сопоставление'), 'warning'));
    }
    const reasonInput = el('textarea'); reasonInput.placeholder = 'Причина решения'; reasonInput.value = priorReasons.get(position.position_id) || '';
    reasonInput.addEventListener('input', () => { priorReasons.set(position.position_id, reasonInput.value); });
    panel.append(reasonInput);
    if (position.prior_card_decision) {
      const d = position.prior_card_decision;
      panel.append(el('p', d.outcome === 'already_accounted' ? 'Уже учтена · карточка ' + d.candidate?.ref?.term_id + ' · ' + d.reason : 'Отдельная позиция · ' + d.reason));
      panel.append(button('Вернуть к проверке', async () => {
        if (!reasonInput.value.trim()) { notify('Укажите причину решения'); return; }
        await decide({expected_revision:position.revision,scope:null,outcome:'reopen',reason:reasonInput.value.trim(),candidate:null});
      }));
    }
    const epoch = ++priorEpoch;
    let searchSequence = 0;
    const date = new Date();
    let criteria = priorCriteria.get(position.position_id);
    if (!criteria) {
      criteria = {kind:'by_text', q:'', term:'', to:date.toISOString().slice(0,10), from:new Date(date.getTime()-30*86400000).toISOString().slice(0,10)};
      priorCriteria.set(position.position_id, criteria);
    }
    const mode = el('select'); mode.setAttribute('aria-label','Режим поиска');
    for (const [value,label] of [['by_text','По тексту'],['by_term','По ID варианта']]) { const option=el('option',label); option.value=value; mode.append(option); }
    mode.value=criteria.kind; mode.addEventListener('change',()=>{ criteria.kind=mode.value; searchSequence += 1; });
    const search = el('input'); search.placeholder = 'Название, ИНН или номер счёта'; search.value=criteria.q;
    const term = el('input'); term.placeholder = 'ID варианта'; term.value=criteria.term;
    const from = el('input'); from.type = 'date'; from.value=criteria.from;
    const to = el('input'); to.type = 'date'; to.value=criteria.to;
    for (const [input,key] of [[search,'q'],[term,'term'],[from,'from'],[to,'to']]) input.addEventListener('input',()=>{criteria[key]=input.value; searchSequence += 1;});
    const results = el('div');
    panel.append(mode, search, term, from, to, button('Найти карточку', async () => {
      const sequence = ++searchSequence;
      const requestedTask = task.id, requestedRevision = position.revision, requestedScope = JSON.stringify(position.prior_card_scope);
      const valid = () => task?.id === requestedTask && active === position.position_id && priorEpoch === epoch && searchSequence === sequence && detail.positions.some(p => p.position_id === position.position_id && p.revision === requestedRevision && JSON.stringify(p.prior_card_scope) === requestedScope);
      const chosen = {...criteria};
      if (chosen.kind === 'by_term' && (!/^[1-9][0-9]*$/.test(chosen.term) || !Number.isSafeInteger(Number(chosen.term)))) { notify('Укажите положительный ID варианта'); return; }
      let cursor = null; let scope = null; const items = []; const seen = new Set();
      do {
        const filter = chosen.kind === 'by_term' ? {kind:'by_term',term_id:Number(chosen.term)} : {kind:'by_text',from:chosen.from,to:chosen.to,q:chosen.q,cursor,limit:100};
        const response = await api(positionPath(position) + '/prior-cards/search', {method:'POST',body:{expected_revision:requestedRevision,filter}});
        if (!valid()) return;
        if (JSON.stringify(response.scope) !== requestedScope || (scope && JSON.stringify(scope) !== JSON.stringify(response.scope))) throw new Error('Контекст поиска изменился. Повторите поиск.');
        scope = response.scope; items.push(...response.result.items); cursor = response.result.next_cursor;
        if (cursor && seen.has(cursor)) throw new Error('Не удалось прочитать все страницы карточек');
        if (cursor) seen.add(cursor);
      } while (cursor);
      results.replaceChildren();
      if (!items.length) results.append(el('p','Карточки не найдены; полнота истории не подтверждена'));
      for (const item of items) {
        const row = el('div', null, 'prior-result');
        row.append(el('span', ['Экземпляр: '+scope.target_instance_ref, 'Чат: '+scope.chat_id, 'ID варианта: '+item.ref.term_id, 'ID предложения: '+item.ref.offer_id, 'ID сообщения: '+item.ref.message_id, 'Статус: '+item.state, 'Ставка: '+(item.source_rate ?? 'не указана')+' ('+item.source_rate_status+')', item.date,item.company_name,item.inn,item.invoice_number,item.subject].filter(Boolean).join(' · ')));
        row.append(button('Уже учтена', async () => {
          if (!valid()) return;
          const reason = reasonInput.value.trim();
          if (!reason) { notify('Укажите причину решения'); return; }
          await decide({expected_revision:position.revision,scope,outcome:'already_accounted',reason,candidate:{ref:item.ref,revision:item.revision}});
        }));
        results.append(row);
      }
    }), results);
    panel.append(button('Отдельная позиция', async () => {
      const reason = reasonInput.value.trim();
      if (!reason) { notify('Укажите причину решения'); return; }
      await decide({expected_revision:position.revision,scope:position.prior_card_scope,outcome:'separate',reason,candidate:null});
    }));
    container.append(panel);
  };
  const dialogue = (position, container) => {
    const panel = el('section', null, 'dialogue');
    panel.append(el('h3', 'Вопросы и уточнения'));
    const positionChecks = new Map();
    const scope = el('fieldset'); scope.append(el('legend', 'Область реплики'));
    scope.append(el('p', 'Без выбранных позиций реплика относится к контексту задачи.'));
    if (!dialoguePositions) dialoguePositions = new Set(position ? [position.position_id] : []);
    detail.positions.forEach((p, index) => {
      const label = el('label'); const check = el('input'); check.type = 'checkbox';
      check.checked = dialoguePositions.has(p.position_id);
      check.addEventListener('change', () => { if (check.checked) dialoguePositions.add(p.position_id); else dialoguePositions.delete(p.position_id); });
      label.append(check, el('span', p.card.company?.name || 'Заявка ' + (index + 1)));
      scope.append(label); positionChecks.set(p.position_id, check);
    });
    panel.append(scope);
    const selectedQuestions = [];
    for (const question of detail.questions) {
      const row = el('div', null, 'question'); const label = el('label');
      const checkbox = el('input'); checkbox.type = 'checkbox'; checkbox.disabled = question.state !== 'open';
      checkbox.checked = !checkbox.disabled && dialogueQuestions.has(question.id);
      checkbox.addEventListener('change', () => { if (checkbox.checked) dialogueQuestions.add(question.id); else dialogueQuestions.delete(question.id); });
      const names = question.position_ids.map(id => {
        const index = detail.positions.findIndex(p => p.position_id === id);
        return index < 0 ? 'неизвестная позиция' : (detail.positions[index].card.company?.name || 'Заявка ' + (index + 1));
      });
      const sourceNames = (question.source_refs || []).map(id => materials.find(m => m.source_version_id === id)?.text || 'Исходное сообщение');
      label.append(checkbox, el('span', question.text + ' · ' + (names.join(', ') || (sourceNames.length ? 'источники: ' + sourceNames.join('; ') : 'контекст задачи')) + (question.blocking ? ' · блокирует запись' : '') + (question.state === 'answered' ? ' · отвечен' : '')));
      row.append(label); selectedQuestions.push({question, checkbox});
      if (question.blocking && question.position_ids.length && question.blocking_issue?.description) {
        row.append(el('p', 'Причина блокировки: ' + question.blocking_issue.description, 'warning'));
        row.append(el('p', 'Проверьте указанные данные и при необходимости выполните независимую проверку, например БИК и счёта или банка. Отметка ответа сама по себе не исправляет данные.'));
      }
      row.append(button(question.state === 'open' ? 'Отметить отвеченным' : 'Вернуть вопрос', async () => {
        try {
          await submit(path() + '/questions/' + encodeURIComponent(question.id) + '/transition', {expected_revision:task.revision,position_ids:question.position_ids,action:question.state === 'open' ? 'answer' : 'reopen',reason:null});
          await refresh();
        } catch (error) {
          if (error.status !== 409) throw error;
          await refresh();
          try {
            let cursor = null; const seen = new Set();
            do {
              const history = await api(path() + '/history' + (cursor ? '?cursor=' + encodeURIComponent(cursor) : ''));
              cursor = history.next_cursor;
              if (cursor && seen.has(cursor)) throw new Error('Повтор курсора');
              if (cursor) seen.add(cursor);
            } while (cursor);
            notify('Вопрос изменился. Задача и история перечитаны; проверьте состояние и повторите действие.');
          } catch { notify('Вопрос изменился. Задача перечитана, но история недоступна; повторите чтение.'); }
        }
      }));
      panel.append(row);
    }
    const input = el('textarea'); input.placeholder = 'Уточнение'; input.value = dialogueDraft;
    input.addEventListener('input', () => { dialogueDraft = input.value; });
    panel.append(input);
    panel.append(button('Отправить уточнение', async () => {
      if (!input.value.trim()) return;
      const selected = selectedQuestions.filter(x => x.checkbox.checked).map(x => x.question);
      const positions = [...positionChecks].filter(([,check]) => check.checked).map(([id]) => id);
      if (selected.some(q => q.position_ids.some(id => !positions.includes(id)))) {
        notify('Выберите все позиции отмеченных вопросов в области реплики'); return;
      }
      const response = await submit(path() + '/messages', {expected_revision:task.revision,text:input.value,position_ids:positions,question_ids:selected.map(q => q.id)});
      dialogueDraft = ''; input.value = ''; dialogueQuestions.clear();
      await refresh();
      if (response.run_id) await poll(response.run_id);
    }));
    panel.append(button('Показать историю диалога', async () => {
      const box = el('div', null, 'dialogue-history');
      panel.querySelector('.dialogue-history')?.remove(); panel.append(box);
      let cursor = null; const seen = new Set(); const entries = [];
      try {
        do {
          const history = await api(path() + '/messages' + (cursor ? '?cursor=' + encodeURIComponent(cursor) : ''));
          entries.push(...history.items); cursor = history.next_cursor;
          if (cursor && seen.has(cursor)) throw new Error('Повтор курсора');
          if (cursor) seen.add(cursor);
        } while (cursor);
      } catch {
        box.append(el('p', 'История загружена не полностью. Повторите чтение.', 'warning'));
      }
      for (const entry of entries) {
        const names = entry.position_ids.map(id => { const index = detail.positions.findIndex(p => p.position_id === id); return index < 0 ? 'неизвестная позиция' : (detail.positions[index].card.company?.name || 'Заявка ' + (index + 1)); });
        box.append(el('p', (entry.role === 'agent' ? 'Агент: ' : 'Оператор: ') + entry.text + '\nОбласть: ' + (names.join(', ') || 'контекст задачи') + (entry.question_ids.length ? ' · вопросы: ' + entry.question_ids.map(id => detail.questions.find(q => q.id === id)?.text || 'недоступен').join('; ') : '')));
      }
    }));
    container.append(panel);
  };
  const renderNow = () => {
    element.replaceChildren();
    if (!task || !detail) { element.className = 'editor'; document.body?.classList?.remove('editor-open'); return; }
    const header = el('header', null, 'editor-header');
    // Title and facts on the left, controls on the right; notes about the sources go under them.
    const bar = el('div', null, 'editor-bar'), heading = el('div', null, 'editor-heading'), tools = el('div', null, 'editor-tools');
    heading.append(el('h2', task.title || 'Разбор заявки'));
    // The rates of the open position (what is saved in its card); the task's own parameters are the fallback.
    const headTerms = detail.positions.find(p => p.position_id === active)?.card.terms || {};
    const kindName = {company:'компания',invoice:'счёт'}[task.kind];
    const sourceRate = headTerms.source_rate ?? task.source_rate, finalRate = headTerms.final_rate ?? task.final_rate;
    const chip = (label, value, empty) => el('span', `${label}: ${value ?? empty}`, 'chip' + (value == null ? ' chip-empty' : ''));
    const meta = el('div', null, 'editor-meta');
    meta.append(chip('Тип', kindName, 'не определён'), chip('Входящая ставка', sourceRate, 'не указана'), chip('Исходящая ставка', finalRate, 'не указана'));
    if (task.state === 'deferred') meta.append(el('span', 'Отложена', 'chip chip-warn'));
    heading.append(meta);
    bar.append(heading, tools);
    header.append(bar);
    if (task.instruction) header.append(el('p', task.instruction));
    if (detail.source_changed) header.append(el('p', 'Исходные сообщения или файлы изменились. Обновите выбор перед записью.', 'warning'));
    for (const edit of detail.source_edits || []) {
      const edited = edit.edited_at && new Date(edit.edited_at).toLocaleString('ru-RU');
      header.append(el('p', 'Исходное сообщение отредактировано' + (edited ? ' · ' + edited : '') + '.', 'warning'));
      header.append(el('p', edit.current_text == null ? 'Актуальный текст недоступен.' : 'Актуальный текст: ' + edit.current_text));
    }
    if (!materialsComplete) header.append(el('p', 'Не удалось полностью прочитать ленту. Показаны последние полученные материалы.', 'warning'));
    if (task.state !== 'completed') {
      const deferred = task.state === 'deferred', label = deferred ? 'Вернуть задачу в работу' : 'Отложить задачу';
      const defer = button(label, async () => {
        const action = task.state === 'deferred' ? 'resume' : 'defer';
        try {
          await submit(path() + '/disposition', {expected_revision:task.revision,position_ids:[],messages:[],action,reason:null});
        } catch (error) {
          if (error?.status >= 400 && error?.status < 500) pending.delete(JSON.stringify(['POST', path() + '/disposition', {expected_revision:task.revision,position_ids:[],messages:[],action,reason:null}]));
          throw error;
        }
        await refresh();
        notify(action === 'defer' ? 'Задача отложена.' : 'Задача возвращена в работу.');
      }, deferred ? 'task-defer task-resume' : 'task-defer');
      // On a narrow screen only the icon is shown: the label stays for screen readers and as a hint.
      defer.title = label; defer.setAttribute('aria-label', label);
      tools.append(defer);
    }
    const position = detail.positions.find(p => p.position_id === active);
    // Once recognised drafts exist the task takes the whole window: source on one side, the filled form on the other.
    const full = fullScreen && detail.positions.length > 0 && Boolean(position);
    element.className = full ? 'editor editor-full' : 'editor';
    document.body?.classList?.toggle('editor-open', full);
    if (detail.positions.length) {
      const toggle = iconButton(full ? 'Свернуть' : 'На весь экран', full ? 'collapse' : 'expand',
        full ? 'Свернуть: показать ленту рядом с задачей' : 'На весь экран: убрать ленту', async () => { fullScreen = !full; render(); });
      toggle.className += ' screen-toggle';
      tools.append(toggle);
    }
    // Closing only takes the task off the screen; its state on the service does not change.
    if (onClose) tools.append(iconButton('Закрыть задачу', 'close', 'Закрыть задачу: убрать с экрана, состояние задачи не меняется', async () => { await onClose(task); }));
    element.append(header);
    const layout = full ? el('div', null, 'review-layout') : element;
    const sourcePane = full ? el('aside', null, 'review-source') : element;
    const mainPane = full ? el('div', null, 'review-main') : element;
    const mainColumn = full ? el('div', null, 'review-column') : element;
    if (full) { mainColumn.append(mainPane); layout.append(sourcePane, mainColumn); element.append(layout); }
    reselectSources(sourcePane);
    displayMaterials(sourcePane, position);
    claimComposition(sourcePane);
    const controls = el('div', null, 'editor-actions');
    const sourceChoice = el('select');
    sourceChoice.setAttribute('aria-label', 'Исходное сообщение для новой заявки');
    for (const sourceId of task.message_versions) {
      const item = materials.find(m => m.source_version_id === sourceId);
      const option = el('option', (item?.text || item?.author || 'Сообщение без текста').slice(0, 120));
      option.value = sourceId;
      sourceChoice.append(option);
    }
    controls.append(sourceChoice, button('Добавить пустую заявку', () => makeDraft(sourceChoice.value)));
    controls.append(button(lastRun ? 'Запустить разбор заново' : 'Запустить разбор', () => analyze(), 'primary'));
    if (!['deferred','completed'].includes(task.state)) sourcePane.append(controls);
    showRun(sourcePane);
    renderOcr(sourcePane);
    if (!detail.positions.length) { element.append(el('p', 'Создайте заявку вручную или запустите разбор.')); dialogue(null, element); return; }
    const tabs = el('nav', null, 'position-tabs'); tabs.setAttribute('aria-label','Заявки в задаче');
    detail.positions.forEach((item, index) => {
      const label = (item.card.company?.name || 'Заявка ' + (index + 1)) + ' · ' + (stateLabel[item.status] || item.status);
      const tab = button(label, async () => { active = item.position_id; render(); }, item.position_id === active ? 'active' : '');
      tab.setAttribute('aria-current', item.position_id === active ? 'true' : 'false');
      tabs.append(tab);
    });
    mainPane.append(tabs);
    if (!position) return;
    buildForm(position, mainPane);
    evidencePanel(position, mainPane);
    bankReview(position, mainPane);
    companyPanel(position, mainPane);
    linksPanel(position, mainPane);
    priorCards(position, mainPane);
    dialogue(position, mainPane);
    // One action: whatever is typed is saved, the links, files and company are filled in, then a single confirmation.
    const action = button('Отправить на сервер', () => sendToServer(position.position_id), 'primary');
    const unavailable = ['deferred','completed'].includes(task.state) ? 'Задача отложена или завершена.'
      : ['already_accounted','submitting','saved','partial','unknown'].includes(position.status) ? 'Заявка уже отправлена или учтена.'
      : !materialsComplete ? 'Не удалось прочитать все сообщения задачи. Обновите страницу.'
      : detail.source_changed ? 'Исходные сообщения изменились. Обновите выбор сообщений.'
      : position.prior_card_review_required ? 'Нужно решение по прежней карточке (раздел «Сопоставить с прежней карточкой»).'
      : task.run_id && (!ocrSnapshotKnown || lastRun?.freshness === 'unknown') ? 'Проверяется актуальность разбора…' : null;
    if (unavailable) action.disabled = true;
    prepareAction = action;
    const footer = el('div', null, 'editor-footer');
    const lackingNow = () => draftValues.get(position.position_id) ? missingRequired(draftValues.get(position.position_id)).map(fieldName) : [];
    const note = el('span', null, 'footer-note');
    const noteText = () => unavailable || (lackingNow().length ? 'Для отправки нужны: ' + lackingNow().join(', ') : '');
    footerSync = () => { note.textContent = noteText(); note.hidden = !note.textContent; };
    footerSync();
    footer.append(note, action);
    // In the full window the bar stays under the scrolling column instead of moving with its content.
    (full ? mainColumn : mainPane).append(footer);
  };
  // What the screen shows depends on these values only.
  let lastSignature = null;
  const signature = () => JSON.stringify([detail, lastRun, ocrSnapshotKnown, materialsComplete, feedComplete, materials, [...acceptedClaims.keys()], active]);
  // A rebuild keeps what the operator did on screen: opened sections, the focused field and the scroll position.
  const detailsKey = node => (node.className || '') + '|' + (node.querySelector?.('summary')?.textContent || '');
  const controlKey = node => [node.tagName, node.getAttribute?.('aria-label') || '', node.getAttribute?.('placeholder') || '', node.className || ''].join('|');
  const captureUi = () => {
    const ui = {open: new Map(), focus: null, scroll: typeof window !== 'undefined' ? window.scrollY : null};
    const seen = new Map();
    for (const node of element.querySelectorAll?.('details') || []) {
      const key = detailsKey(node), n = seen.get(key) || 0;
      seen.set(key, n + 1);
      ui.open.set(key + '#' + n, node.open);
    }
    const focused = document.activeElement;
    if (focused && element.contains?.(focused) && focused !== element) {
      const key = controlKey(focused);
      const peers = [...element.querySelectorAll('input, textarea, select, button')].filter(node => controlKey(node) === key);
      ui.focus = {key, index: peers.indexOf(focused), start: focused.selectionStart, end: focused.selectionEnd};
    }
    return ui;
  };
  const restoreUi = ui => {
    const seen = new Map();
    for (const node of element.querySelectorAll?.('details') || []) {
      const key = detailsKey(node), n = seen.get(key) || 0;
      seen.set(key, n + 1);
      if (ui.open.has(key + '#' + n)) node.open = ui.open.get(key + '#' + n);
    }
    if (ui.focus) {
      const peers = [...element.querySelectorAll('input, textarea, select, button')].filter(node => controlKey(node) === ui.focus.key);
      const target = peers[ui.focus.index];
      if (target && !target.disabled) {
        target.focus({preventScroll: true});
        if (ui.focus.start != null) try { target.setSelectionRange(ui.focus.start, ui.focus.end); } catch { /* not a text field */ }
      }
    }
    if (ui.scroll != null && typeof window !== 'undefined' && Math.abs(window.scrollY - ui.scroll) > 1) window.scrollTo(0, ui.scroll);
  };
  const render = () => {
    footerSync = null;
    const ui = captureUi();
    renderNow();
    restoreUi(ui);
    lastSignature = signature();
  };
  // Unsaved input of the operator: an edited form or an unsent reply. With `all`, the hidden tasks of this page count too.
  const unsavedIn = (values, reply) => Boolean(reply?.trim()) || Array.from(values?.values() || []).some(operatorEdited);
  const hasUnsaved = ({all = false} = {}) => Boolean(task) && unsavedIn(draftValues, dialogueDraft)
    || all && Array.from(taskStates).some(([id, saved]) => id !== task?.id && unsavedIn(saved.draftValues, saved.dialogueDraft));
  return {element, load, refresh, stop, hasUnsaved, analyze};
}
