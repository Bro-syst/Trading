/* Confirmation of the frozen server-bound snapshot and readback. */
const statusText = {
  queued: "В очереди", running: "Идёт запись", partial: "Записано частично",
  unknown: "Нужна сверка", completed: "Записано и сверено", failed: "Запись не выполнена",
  saved: "Записано и сверено", prepared: "Ожидает выполнения", sending: "Отправляется",
  confirmed: "Подтверждено", rejected: "Отклонено", position_conflict: "Конфликт карточки",
  readback_unavailable: "Не удалось получить карточку", readback_mismatch: "Данные отличаются",
  readback_stale: "Данные изменились", match: "Совпадает", mismatch: "Есть расхождения",
  unavailable: "Недоступно", stale: "Устарело",
};
const roleText = { primary: "Основное сообщение", supporting: "Дополнительный источник", company: "Компания", invoice: "Счёт" };

function element(tag, text, className) {
  const item = document.createElement(tag);
  if (text !== undefined && text !== null) item.textContent = String(text);
  if (className) item.className = className;
  return item;
}

function button(label, action, className) {
  const item = element("button", label, className);
  item.type = "button";
  item.addEventListener("click", action);
  return item;
}

function addField(list, label, value) {
  const term = element("dt", label);
  const description = element("dd", value === null || value === undefined || value === "" ? "Не указано" : value);
  list.append(term, description);
}

function details(label, content, opened = false) {
  const container = element("details");
  container.open = opened;
  container.append(element("summary", label), content);
  return container;
}

function formatValue(value) {
  return JSON.stringify(value, null, 2);
}

function jsonBlock(value) {
  const block = element("pre");
  block.textContent = typeof value === "string" ? value : formatValue(value);
  return block;
}

function materialName(materials, id) {
  for (const item of materials || []) {
    const file = (item.attachments || []).find((candidate) => candidate.version_id === id);
    if (file) return file.name || "Файл";
  }
  return id;
}

function errorMessage(error) {
  const code = error?.code || error?.body?.code;
  return ({
    snapshot_changed: "Исходные данные изменились. Обновите задачу и подготовьте её заново.",
    stale_revision: "Данные изменились. Обновите задачу и подготовьте её заново.",
    unsupported_capability: "Целевой сервер не поддерживает необходимый вариант API.",
    target_changed: "Целевой сервер изменился. Проверьте привязку и подготовьте карточку заново.",
    server_unavailable: "Сервер недоступен. Повторите проверку позже.",
    session_expired: "Сессия завершилась. Войдите снова.",
    blocked: "Заявку пока нельзя отправить: значения формы не подтверждены связанными сообщениями. Проверьте раздел «Сообщения и файлы заявки».",
    prior_card_review_required: "Нужно решение по прежней карточке: откройте раздел «Сопоставить с прежней карточкой».",
    not_found: "Данные для подтверждения не найдены. Обновите задачу.",
    idempotency_conflict: "Этот ключ уже использован для другого действия. Требуется сверка.",
    archive_unavailable: "Архив недоступен. Проверьте доступ к файлам.",
  })[code] || "Не удалось выполнить действие. Проверьте состояние и повторите.";
}

async function sha256(value) {
  const bytes = new TextEncoder().encode(value);
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(digest), (part) => part.toString(16).padStart(2, "0")).join("");
}

export function createApproval({ api, notify = () => {}, onSaved = () => {} }) {
  const root = element("section", undefined, "approval-panel");
  root.setAttribute("aria-label", "Подтверждение карточки");
  root.hidden = true;
  let generation = 0;
  let timer = null;
  let context = null;
  let pending = null;
  let currentSubmission = null;
  let observedId = null;
  let completedNotified = false;
  let mutationBusy = false;
  let readGeneration = 0;
  let markdownPending = null;

  function clearTimer() {
    if (timer !== null) clearTimeout(timer);
    timer = null;
  }

  function storageKey(taskId, positionIds) {
    return `local-analysis-approval-${taskId}-${[...positionIds].sort().join("-")}`;
  }

  function remember() {
    if (!context || !pending) return;
    localStorage.setItem(storageKey(context.task.id, context.positionIds), JSON.stringify(pending));
  }

  function forget() {
    if (context) localStorage.removeItem(storageKey(context.task.id, context.positionIds));
    pending = null;
  }

  function loadPending(taskId, positionIds) {
    try {
      const value = JSON.parse(localStorage.getItem(storageKey(taskId, positionIds)));
      if (!value || typeof value.key !== "string" || typeof value.body?.submission_id !== "string") return null;
      return value;
    } catch {
      return null;
    }
  }

  function close() {
    generation += 1;
    readGeneration += 1;
    clearTimer();
    root.hidden = true;
  }

  function heading(title) {
    const header = element("header", undefined, "approval-header");
    header.append(element("h2", title), button("Закрыть", close, "button-secondary"));
    return header;
  }

  function showError(message) {
    const banner = element("p", message, "notice notice-error");
    banner.setAttribute("role", "alert");
    root.append(banner);
  }

  function cardView(position) {
    const section = element("section", undefined, "approval-card");
    section.append(element("h3", `Карточка · ${position.position_id}`));
    const card = position.card;
    const fields = element("dl", undefined, "detail-list");
    addField(fields, "Тип", card.kind === "invoice" ? "Счёт" : card.kind === "company" ? "Компания" : card.kind);
    addField(fields, "Компания", card.company?.name);
    addField(fields, "ИНН", card.company?.inn);
    addField(fields, "КПП", card.company?.kpp);
    addField(fields, "ОГРН / ОГРНИП", card.company?.ogrn);
    addField(fields, "БИК", card.bank?.bik);
    addField(fields, "Расчётный счёт", card.bank?.account);
    addField(fields, "Проверка реквизитов", card.bank?.check);
    addField(fields, "Ставка источника", card.terms?.source_rate);
    addField(fields, "Наценка, п.п.", card.terms?.markup_pp);
    addField(fields, "Итоговая ставка", card.terms?.final_rate);
    addField(fields, "Предмет", card.terms?.subject);
    addField(fields, "Назначение платежа", card.terms?.payment_purpose);
    addField(fields, "Срок", card.terms?.delivery_original);
    addField(fields, "Условия", card.terms?.conditions);
    addField(fields, "Ограничения", card.terms?.restrictions);
    if (card.invoice) {
      addField(fields, "Номер счёта", card.invoice.number);
      addField(fields, "Дата счёта", card.invoice.date);
      addField(fields, "Срок оплаты", card.invoice.due_date);
      addField(fields, "Сумма", card.invoice.amount);
      addField(fields, "Валюта", card.invoice.currency);
      addField(fields, "Описание", card.invoice.description);
    }
    addField(fields, "Текст для клиента", position.client_text);
    section.append(fields);
    const identity = position.enrichment?.dadata_assessment;
    section.append(element("p", identity
      ? `Сверка компании: ${identity.status}, ${identity.checked_at || "дата неизвестна"}`
      : "Сверка компании не выполнялась", "muted"));
    section.append(details("Все значения и происхождение", jsonBlock(position)));
    return section;
  }

  function resultView(submission) {
    currentSubmission = submission;
    if (markdownPending?.id === submission.id && submission.positions?.length &&
        submission.positions.every(item => item.markdown_state === "updated")) markdownPending = null;
    root.replaceChildren(heading("Результат записи"));
    root.append(element("p", statusText[submission.state] || submission.state, `result-state state-${submission.state}`));
    for (const item of submission.positions || []) {
      const section = element("section", undefined, "approval-result");
      section.append(element("h3", statusText[item.state] || item.state));
      // Rejected means nothing was confirmed on the server: the draft is editable again, a new send decides everything anew
      // (for example a company that appeared meanwhile is then found and chosen instead of being created twice).
      if (item.state === "rejected") section.append(element("p", "На сервер ничего не записано. Отправьте заявку заново: компания и остальные данные будут проверены по текущему состоянию сервера.", "notice notice-warning"));
      const list = element("dl", undefined, "detail-list");
      addField(list, "ID позиции", item.position_id);
      addField(list, "Карточка на сервере", item.server_ids?.offer_id);
      addField(list, "Варианты на сервере (term_id)", item.server_ids?.term_ids?.join(", "));
      addField(list, "Компания на сервере", item.server_ids?.company_id);
      addField(list, "Счёт на сервере", item.server_ids?.invoice_id);
      addField(list, "Сверка", statusText[item.reconciliation?.comparison?.status] || item.reconciliation?.comparison?.status || "Ещё не выполнена");
      addField(list, "Рабочий Markdown", item.markdown_state === "updated" ? "Обновлён оператором" : item.markdown_state === "unavailable" ? "Недоступен" : "Требует отдельного обновления");
      section.append(list);
      for (const edit of item.source_edits || []) {
        const edited = edit.edited_at && new Date(edit.edited_at).toLocaleString("ru-RU");
        section.append(element("p", "Исходное сообщение отредактировано" + (edited ? ` · ${edited}` : "") + ".", "notice notice-warning"));
        section.append(details("Актуальный текст исходника", element("p", edit.current_text == null ? "Актуальный текст недоступен." : edit.current_text)));
      }
      if (item.steps?.length) {
        const steps = element("ul");
        for (const step of item.steps) steps.append(element("li", `${step.name}: ${statusText[step.state] || step.state}`));
        section.append(details("Этапы записи", steps));
      }
      if (item.reconciliation?.comparison?.differences?.length) {
        section.append(details("Расхождения", jsonBlock(item.reconciliation.comparison.differences), true));
      }
      if (item.reconciliation?.issues?.length) section.append(details("Ошибки сверки", jsonBlock(item.reconciliation.issues), true));
      if (item.position_conflict) {
        const conflict = item.position_conflict;
        section.append(element("p", conflict.state === "observed"
          ? "На сервере обнаружена другая версия позиции. Сравните её с подтверждёнными данными и решите, как продолжить."
          : "Текущее состояние позиции пока недоступно. Повторная запись не выполняется.", "notice notice-warning"));
        if (conflict.confirmed?.state === "available") {
          section.append(element("p", `Подтверждённые данные · локальная ревизия ${conflict.confirmed.local_position_revision}`, "muted"));
          section.append(details("Подтверждённая позиция", jsonBlock({card: conflict.confirmed.card, client_text: conflict.confirmed.client_text}), true));
        } else {
          section.append(element("p", "Подтверждённый снимок недоступен или не прошёл проверку целостности.", "notice notice-warning"));
        }
        if (conflict.state === "observed") {
          section.append(element("p", `Наблюдение сервера · ревизия ${conflict.revision} · ${conflict.observed_at}`, "muted"));
          section.append(details("Позиция на сервере при наблюдении", jsonBlock(conflict.current), true));
        } else {
          section.append(element("p", conflict.state === "pending" ? "Ожидается чтение позиции с сервера." : "Наблюдение сервера недоступно.", "muted"));
        }
      }
      if (item.readback?.enrichment) {
        const freshness = item.readback.enrichment.assessment_freshness;
        const freshnessText = {current: "Ревизия компании совпадает с проверенной", stale: "Компания изменилась после проверки", unknown: "Актуальность неизвестна", not_applicable: "Оценка отсутствует"};
        section.append(element("p", `Актуальность сверки компании: ${freshnessText[freshness] || "Неизвестна"}.`, "muted"));
      }
      if (item.readback) section.append(details("Карточка, прочитанная с сервера", jsonBlock(item.readback)));
      root.append(section);
    }
    const actions = element("div", undefined, "actions");
    actions.append(button("Обновить состояние", () => poll(false), "button-secondary"));
    if (["unknown", "partial", "failed"].includes(submission.state)) {
      if (submission.state !== "failed" || (submission.positions || []).some(item =>
        item.state === "position_conflict" && ["pending", "unavailable"].includes(item.position_conflict?.state))) {
        actions.append(button("Сверить с сервером", reconcile, "button-secondary"));
      }
      if (pending && ["unknown", "partial"].includes(submission.state)) {
        actions.append(button("Продолжить прежнюю запись", continuePrevious, "button-secondary"));
      }
    }
    if (submission.state === "unknown") root.append(element("p", "Исход неизвестен. Сначала выполните сверку; отсутствие записи при проверке не доказывает отсутствие выполнения.", "notice notice-warning"));
    if (submission.state === "partial") root.append(element("p", "Проверьте результат каждой позиции. Сверка не создаёт новую карточку.", "notice notice-warning"));
    if (submission.state === "completed") root.append(element("p", "Сохранение не означает передачу клиенту или проверку банка.", "muted"));
    root.append(actions);
    const eligible = submission.state === "completed" && submission.positions?.length &&
      submission.positions.every(item => item.state === "saved" && item.readback &&
        item.reconciliation?.comparison?.status === "match");
    if (eligible && submission.positions.some(item => item.markdown_state !== "updated")) {
      const section = element("section", undefined, "approval-card");
      section.append(element("h3", "Ручной учёт в Markdown"),
        element("p", "После отдельного обновления журнала подтвердите его для всех позиций этой записи. Приложение не изменяет журнал."));
      if (markdownPending?.id === submission.id) {
        section.append(element("p", "Исход отметки неизвестен. Повтор использует те же данные и ключ.", "notice notice-warning"),
          button("Повторить прежнюю отметку", () => markMarkdown(markdownPending), "button-secondary"));
      } else {
        const form = element("form");
        const sourceLabel = element("label", "Ссылка или обозначение записи журнала ");
        const source = element("input"); source.type = "text"; source.required = true; source.maxLength = 4096;
        sourceLabel.append(source);
        const reasonLabel = element("label", "Основание подтверждения ");
        const reason = element("input"); reason.type = "text"; reason.required = true; reason.maxLength = 4096;
        reasonLabel.append(reason);
        const consentLabel = element("label");
        const consent = element("input"); consent.type = "checkbox"; consent.required = true;
        consentLabel.append(consent, element("span", "Я отдельно обновил журнал по всем позициям этой записи."));
        const submitButton = element("button", "Подтвердить обновление журнала", "button-secondary");
        submitButton.type = "submit";
        form.append(sourceLabel, reasonLabel, consentLabel, submitButton);
        form.addEventListener("submit", event => {
          event.preventDefault();
          if (!consent.checked || !source.value.trim() || !reason.value.trim()) return;
          const request = {id: submission.id, key: crypto.randomUUID(), body: {
            action: "confirm_updated", source_ref: source.value, reason: reason.value,
          }};
          markMarkdown(request);
        });
        section.append(form);
      }
      root.append(section);
    }
    if (submission.state === "completed") {
      if (!completedNotified) {
        completedNotified = true;
        onSaved(submission);
      }
      forget();
    }
  }

  async function poll(schedule = true, conflictReads = 0) {
    clearTimer();
    if (!observedId) return;
    const current = generation;
    const read = ++readGeneration;
    const identifier = observedId;
    try {
      const response = await api(`/submissions/${identifier}`);
      if (current !== generation || read !== readGeneration) return;
      if (response.schema_version !== 3 || response.submission?.id !== identifier) throw new Error("Некорректный ответ о записи.");
      resultView(response.submission);
      const awaitingConflict = (response.submission.positions || []).some(item =>
        item.state === "position_conflict" && ["pending", "unavailable"].includes(item.position_conflict?.state));
      if (schedule && (["queued", "running"].includes(response.submission.state) || (conflictReads > 0 && awaitingConflict))) {
        timer = setTimeout(() => poll(true, Math.max(0, conflictReads - 1)), 1500);
      }
    } catch (error) {
      if (current !== generation || read !== readGeneration) return;
      root.replaceChildren(heading("Состояние записи"));
      showError(errorMessage(error));
      root.append(element("p", "Результат записи неизвестен. Используйте сверку или повторите прежнее подтверждение."));
      const actions = element("div", undefined, "actions");
      actions.append(button("Проверить состояние", () => poll(false)), button("Сверить с сервером", reconcile));
      if (pending) actions.append(button("Продолжить прежнюю запись", continuePrevious));
      root.append(actions);
    }
  }

  async function markMarkdown(request) {
    if (mutationBusy) return;
    mutationBusy = true;
    markdownPending = request;
    const current = generation;
    clearTimer();
    readGeneration += 1;
    root.replaceChildren(heading("Отметка рабочего журнала"), element("p", "Сохраняем подтверждение оператора."));
    try {
      const response = await api(`/submissions/${encodeURIComponent(request.id)}/markdown-status`,
        {method: "POST", body: request.body, key: request.key});
      if (response.schema_version !== 3) throw new Error("invalid response");
      markdownPending = null;
    } catch (error) {
      // An HTTP response is definitive. Network/invalid responses retain the exact key and body.
      if (error?.status >= 400 && error.status < 500) markdownPending = null;
      if (current === generation) notify(errorMessage(error), "error");
    } finally {
      mutationBusy = false;
    }
    if (current === generation) await poll(false);
  }

  async function reconcile() {
    if (!observedId || mutationBusy) return;
    mutationBusy = true;
    const current = generation;
    const identifier = observedId;
    clearTimer();
    readGeneration += 1;
    root.replaceChildren(heading("Сверка"), element("p", "Проверяем состояние записи."));
    try {
      await api(`/submissions/${identifier}/reconcile`, { method: "POST", body: {}, key: crypto.randomUUID() });
    } catch (error) {
      if (current === generation) notify(errorMessage(error), "error");
    } finally {
      mutationBusy = false;
    }
    if (current === generation) await poll(true, 5);
  }

  async function continuePrevious() {
    if (!pending || mutationBusy) return;
    mutationBusy = true;
    const current = generation;
    const previous = pending;
    clearTimer();
    readGeneration += 1;
    root.replaceChildren(heading("Продолжение записи"), element("p", "Проверяем прежнюю операцию."));
    try {
      // A missing result does not prove that the first request did not commit.
      // A retry, when explicitly requested, uses exactly the original ID, body and key.
      try { await api(`/submissions/by-key/${encodeURIComponent(previous.key)}`); } catch { /* still use the original operation */ }
      if (current !== generation) return;
      await api("/submissions", { method: "POST", body: previous.body, key: previous.key });
    } catch (error) {
      if (current === generation) notify(errorMessage(error), "error");
    } finally {
      mutationBusy = false;
    }
    if (current === generation) await poll(true);
  }

  async function submit(snapshot) {
    if (pending || mutationBusy) return;
    mutationBusy = true;
    const current = generation;
    pending = {
      key: crypto.randomUUID(),
      body: { submission_id: crypto.randomUUID(), snapshot_id: snapshot.id, snapshot_hash: snapshot.hash,
        position_ids: snapshot.positions.map((position) => position.position_id) },
    };
    observedId = pending.body.submission_id;
    try {
      remember();
    } catch {
      pending = null;
      observedId = null;
      mutationBusy = false;
      showError("Не удалось сохранить данные для восстановления операции. Запись не начата.");
      return;
    }
    root.replaceChildren(heading("Отправка на сервер"), element("p", "Заявка поставлена в очередь. Проверяем результат."));
    try {
      const result = await api("/submissions", { method: "POST", body: pending.body, key: pending.key });
      if (result.schema_version !== 3 || result.submission_id !== pending.body.submission_id) throw new Error("Некорректный ответ о записи.");
    } catch (error) {
      if (current === generation) notify(errorMessage(error), "error");
    } finally {
      mutationBusy = false;
    }
    if (current === generation) await poll(true);
  }

  // options.resolve(blocking, warnings) may fix what the service still finds missing (links, company, a stale
  // DaData check) and returns true to prepare again, or {question} to ask the operator; options.currentTask
  // gives the task after such a fix.
  async function prepare(task, positionIds, materials, options = {}) {
    const current = ++generation;
    root.hidden = false;
    root.replaceChildren(heading("Отправка на сервер"), element("p", "Проверяем заявку и заполняем недостающее…"));
    let response, question = null;
    try {
      for (let round = 0; ; round += 1) {
        task = options.currentTask?.() || task;
        response = await api(`/tasks/${task.id}/prepare`, {
          method: "POST", body: { expected_revision: task.revision, position_ids: positionIds }, key: crypto.randomUUID(),
        });
        const snapshot = response.snapshot;
        if (![2,3].includes(response.schema_version) || !snapshot || snapshot.task_revision !== task.revision ||
            !snapshot.id || !snapshot.hash || !Array.isArray(snapshot.positions) ||
            snapshot.positions.length !== positionIds.length ||
            positionIds.some((id) => !snapshot.positions.some((position) => position.position_id === id))) {
          throw new Error("Состав ответа не совпадает с выбранными позициями.");
        }
        if (current !== generation) return;
        if (!options.resolve || round >= 4) break;
        const outcome = await options.resolve(response.blocking || [], response.warnings || []);
        if (current !== generation) return;
        if (outcome === true) continue;
        if (outcome?.question) question = outcome.question;
        break;
      }
      const snapshot = response.snapshot;
      const sourceIds = [...new Set(snapshot.positions.flatMap((position) => position.sources.map((source) => source.local_source_version_id)))];
      const previews = await Promise.all(sourceIds.map(async (sourceId) => {
        const preview = await api(`/tasks/${task.id}/snapshots/${snapshot.id}/sources/${sourceId}/raw-preview`);
        if (![2,3].includes(preview.schema_version) || preview.snapshot_id !== snapshot.id || preview.snapshot_hash !== snapshot.hash ||
            preview.source_version_id !== sourceId || typeof preview.raw_update_json !== "string" ||
            await sha256(preview.raw_update_json) !== preview.raw_update_sha256) {
          throw new Error("Не удалось подтвердить исходное сообщение для передачи.");
        }
        JSON.parse(preview.raw_update_json);
        return preview;
      }));
      if (current !== generation) return;
      renderSnapshot(snapshot, response.blocking || [], response.warnings || [], previews, materials,
        {question, again: () => prepare(task, positionIds, materials, options), ...options});
    } catch (error) {
      if (current !== generation) return;
      root.replaceChildren(heading("Отправка на сервер"));
      showError(errorMessage(error));
      const section = options.sectionFor?.(error?.code || error?.body?.code);
      const actions = element("div", undefined, "actions");
      if (section && options.goto) actions.append(button("Перейти к исправлению", () => { close(); options.goto(section); }, "button-primary"));
      actions.append(button("Повторить", () => prepare(task, positionIds, materials, options), "button-secondary"));
      root.append(actions);
    }
  }

  const resolutionText = (resolution) => resolution?.action === "create" ? "будет создана новая"
    : resolution?.action === "use_existing" ? `существующая, № ${resolution.existing_company_id}` : "не выбрана";

  // A short summary of what goes to the server; the full composition stays one click away.
  function summaryView(position, materials) {
    const card = position.card;
    const section = element("section", undefined, "approval-card approval-summary");
    const list = element("dl", undefined, "detail-list");
    addField(list, "Компания", [card.company?.name, card.company?.inn && `ИНН ${card.company.inn}`].filter(Boolean).join(" · "));
    addField(list, "В приложении", resolutionText(position.enrichment?.company_resolution));
    addField(list, "Банк", [card.bank?.bik && `БИК ${card.bank.bik}`, card.bank?.account].filter(Boolean).join(" · "));
    const source = card.terms?.source_rate ? `${card.terms.source_rate} %` : "не указана (торг)";
    addField(list, "Ставка", card.terms?.final_rate ? `${source} → ${card.terms.final_rate} %` : source);
    if (card.kind === "invoice" && card.invoice) addField(list, "Счёт", [card.invoice.number, card.invoice.amount].filter(Boolean).join(" · "));
    addField(list, "Сообщения", `${position.sources.length}`);
    const attached = position.files.filter((file) => file.attach).map((file) => materialName(materials, file.local_attachment_version_id));
    addField(list, "Файлы", attached.length ? attached.join(", ") : "без файлов");
    if (position.client_text) addField(list, "Текст для клиента", position.client_text);
    section.append(list);
    return section;
  }

  function renderSnapshot(snapshot, blocking, warnings, previews, materials, options = {}) {
    root.replaceChildren(heading("Отправка на сервер"));
    let unavailableFile = false;
    const fileLists = [];
    for (const position of snapshot.positions) {
      root.append(summaryView(position, materials));
      const files = element("ul");
      if (!position.files.length) files.append(element("li", "Файлы не выбраны"));
      for (const file of position.files) {
        const row = element("li", `${materialName(materials, file.local_attachment_version_id)} — ${roleText[file.role] || file.role}, ${file.attach ? "прикрепить" : "не прикреплять"}; SHA-256: ${file.sha256}`);
        const source = (materials || []).find(item => item.source_version_id === file.source_version_id);
        const original = (source?.attachments || []).find(item => item.version_id === file.local_attachment_version_id);
        if (original?.id && original.received === "saved" && original.sha256 === file.sha256) {
          const link = element("a", " Открыть оригинал");
          link.href = `/local/v1/files/${encodeURIComponent(original.id)}/preview?version_id=${encodeURIComponent(original.version_id)}`;
          link.target = "_blank";
          link.rel = "noopener noreferrer";
          row.append(link);
        } else {
          unavailableFile = true;
          row.append(element("span", " · Оригинал недоступен или его версия не подтверждена"));
        }
        files.append(row);
      }
      fileLists.push([position, files]);
    }
    const question = options.question;
    if (question) {
      const box = element("section", undefined, "approval-question");
      box.append(element("p", question.text));
      const choices = element("div", undefined, "actions");
      for (const option of question.options || []) {
        choices.append(button(option.label, async (event) => {
          for (const item of choices.querySelectorAll?.("button") || []) item.disabled = true;
          try { await option.run(); } catch (error) { notify(errorMessage(error), "error"); }
          await options.again?.();
        }, "button-secondary"));
      }
      box.append(choices);
      root.append(box);
    }
    const remaining = blocking.filter((issue) => !(question && issue.code === "company_resolution_required"));
    if (remaining.length) {
      const list = element("ul", undefined, "notice notice-error approval-blocking");
      for (const issue of remaining) {
        const item = element("li", issue.description || issue.code);
        const section = options.sectionFor?.(issue.code);
        if (section && options.goto) item.append(button("Перейти", () => { close(); options.goto(section); }, "button-text"));
        list.append(item);
      }
      root.append(element("h3", "Что нужно исправить"), list);
    }
    if (warnings.length) {
      const list = element("ul", undefined, "notice notice-warning");
      for (const issue of warnings) list.append(element("li", issue.description || issue.code));
      root.append(list);
    }
    if (unavailableFile) root.append(element("p", "Отправка недоступна: обновите задачу и проверьте все версии файлов.", "notice notice-error"));

    // Everything that is sent, for whoever wants to check it: the target, the full card, the files and the raw updates.
    const more = element("div", undefined, "approval-more");
    const target = element("dl", undefined, "detail-list");
    addField(target, "Сервер", snapshot.target.label || snapshot.target.origin);
    addField(target, "Экземпляр", snapshot.target.instance_ref);
    addField(target, "Чат архива", snapshot.target.archive_chat_id);
    if (snapshot.source_identity) {
      addField(target, "Источник", "WhatsApp");
      addField(target, "Сессия", snapshot.source_identity.session_id);
      addField(target, "ID исходного чата", snapshot.source_identity.source_chat_id);
      addField(target, "Архив", snapshot.source_identity.archive_namespace);
    }
    addField(target, "Чат приложения", snapshot.target.target_chat_id);
    addField(target, "Версия привязки", snapshot.target.mapping_revision);
    more.append(target);
    for (const position of snapshot.positions) more.append(cardView(position));
    for (const [, files] of fileLists) more.append(details("Файлы позиции", files, true));
    more.append(element("p", snapshot.source_identity ? "Проверяется полный исходный webhook WhatsApp. Закройте это окно, чтобы отказаться от отправки." : "На сервер передаётся полный исходный Telegram update, включая вложенный контекст. Закройте это окно, чтобы отказаться от отправки.", "notice notice-warning"));
    for (const preview of previews) {
      const item = (materials || []).find((material) => material.source_version_id === preview.source_version_id);
      const label = item ? `${item.author || "Источник"} · ${item.sent_at || ""}` : preview.source_version_id;
      const received = item?.received_at || "неизвестно";
      more.append(details(`Полное исходное сообщение — ${label}; получено: ${received}`, jsonBlock(preview.raw_update_json)));
    }
    root.append(details("Что именно уйдёт на сервер: карточка, файлы и исходные сообщения целиком", more));

    const actions = element("div", undefined, "actions approval-actions");
    const send = button("Подтвердить и отправить", () => submit(snapshot), "button-primary");
    send.disabled = Boolean(blocking.length) || !previews.length || unavailableFile;
    actions.append(send, button("Отмена", close, "button-secondary"));
    root.append(actions);
  }

  async function open(task, positionIds, materials = [], options = {}) {
    clearTimer();
    context = { task, positionIds, materials };
    completedNotified = false;
    pending = loadPending(task.id, positionIds);
    observedId = pending?.body.submission_id || null;
    if (pending) {
      generation += 1;
      root.hidden = false;
      await poll(true);
      return;
    }
    await prepare(task, positionIds, materials, options);
  }

  async function openSubmission(task, submissionId, positionIds = [], materials = []) {
    clearTimer();
    generation += 1;
    context = { task, positionIds, materials };
    completedNotified = false;
    const saved = loadPending(task.id, positionIds);
    pending = saved?.body.submission_id === submissionId ? saved : null;
    observedId = submissionId;
    root.hidden = false;
    await poll(true);
  }

  return { element: root, open, openSubmission, close, stop: close };
}
