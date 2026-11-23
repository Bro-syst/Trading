/* Manual intake: files and text taken from WhatsApp become messages of a "WhatsApp · name" chat.
   The server keeps them like collected messages (see manual_source.py); here only the input is handled. */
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

export const MAX_FILE = 20 * 1024 * 1024;
export const MAX_FILES = 20;
const PREFIX = /^whatsapp\s*·\s*/i;
// Collected Telegram chat ids are far above this bound; manual chats are created below it.
const MANUAL_BOUND = -8000000000000000n;

export const isManualChat = chat => {
  try { return BigInt(chat?.telegram_chat_id) <= MANUAL_BOUND; } catch { return false; }
};
export const manualName = chat => String(chat?.name || '').replace(PREFIX, '');

const typeOk = file => /\.(pdf|png|jpe?g)$/i.test(file.name || '') || ['application/pdf', 'image/png', 'image/jpeg'].includes(file.type);
export const formatSize = size => size >= 1048576 ? (size / 1048576).toFixed(1).replace('.', ',') + ' МБ' : Math.max(1, Math.round(size / 1024)) + ' КБ';

/** Splits dropped files into the ones the server can take and the ones to report back. */
export function sortOutFiles(files, already = []) {
  const accepted = [], skipped = [];
  for (const file of files) {
    const name = file.name || 'без имени';
    if (!typeOk(file)) skipped.push(`${name}: нужен PDF, PNG или JPEG`);
    else if (!file.size) skipped.push(`${name}: файл пустой`);
    else if (file.size > MAX_FILE) skipped.push(`${name}: больше 20 МБ`);
    else if (already.length + accepted.length >= MAX_FILES) skipped.push(`${name}: не больше ${MAX_FILES} файлов за раз`);
    else accepted.push(file);
  }
  return {accepted, skipped};
}

export function createIntake({api, notify, toast = () => {}, chats = () => [], active = () => null, onAdded = async () => {}}) {
  const root = element('section', 'intake');
  root.hidden = true;
  const state = {files: [], busy: false, hint: false};

  const title = element('h3', '', 'Добавить из WhatsApp');
  const lead = element('p', 'muted', 'Перетащите сюда файлы из WhatsApp или вставьте скопированный текст. Они появятся в ленте как обычные сообщения.');
  const nameLabel = element('label', 'field');
  const nameInput = element('input');
  nameInput.setAttribute('list', 'intake-chat-names');
  nameInput.placeholder = 'Например, ООО Ромашка';
  nameInput.setAttribute('aria-label', 'Название чата WhatsApp');
  const names = element('datalist');
  names.id = 'intake-chat-names';
  nameLabel.append(element('span', '', 'Чат WhatsApp'), nameInput, names);
  const textLabel = element('label', 'field');
  const textInput = element('textarea');
  textInput.rows = 4;
  textInput.placeholder = 'Вставьте текст сообщения (⌘V). Если есть файлы, текст станет подписью к первому.';
  textInput.setAttribute('aria-label', 'Текст сообщения');
  textLabel.append(element('span', '', 'Текст'), textInput);
  const drop = element('div', 'intake-drop');
  drop.tabIndex = 0;
  drop.setAttribute('role', 'button');
  drop.setAttribute('aria-label', 'Выбрать файлы');
  drop.append(element('strong', '', 'Перетащите файлы сюда'), element('span', 'muted', 'или нажмите, чтобы выбрать. PDF, PNG, JPEG до 20 МБ.'));
  const picker = element('input');
  picker.type = 'file';
  picker.multiple = true;
  picker.accept = '.pdf,.png,.jpg,.jpeg,application/pdf,image/png,image/jpeg';
  picker.hidden = true;
  const list = element('ul', 'intake-files');
  const more = element('details', 'intake-more');
  const authorLabel = element('label', 'field');
  const authorInput = element('input');
  authorInput.placeholder = 'Кто написал (необязательно)';
  authorInput.setAttribute('aria-label', 'Отправитель');
  authorLabel.append(element('span', '', 'Отправитель'), authorInput);
  more.append(element('summary', '', 'Дополнительно'), authorLabel);
  const status = element('p', 'intake-status');
  status.setAttribute('role', 'status');
  const submit = action('Добавить в ленту', () => send(), 'button-primary');
  const close = action('Закрыть', () => setOpen(false), 'button-quiet');
  const buttons = element('div', 'intake-actions');
  buttons.append(submit, close);
  root.append(title, lead, nameLabel, textLabel, drop, picker, list, more, status, buttons);

  const say = text => { status.textContent = text || ''; };
  const sync = () => {
    list.replaceChildren();
    for (const file of state.files) {
      const item = element('li');
      item.append(element('span', 'intake-file-name', file.name || 'без имени'), element('span', 'muted', formatSize(file.size)),
        action('✕', () => { state.files = state.files.filter(other => other !== file); sync(); }, 'button-quiet'));
      item.lastChild.setAttribute('aria-label', `Убрать ${file.name}`);
      list.append(item);
    }
    // The "name the chat" reminder is only true while the name is empty.
    if (state.hint && nameInput.value.trim()) { state.hint = false; say(''); }
    submit.disabled = state.busy || !nameInput.value.trim() || (!textInput.value.trim() && !state.files.length);
    submit.textContent = state.busy ? 'Добавление…' : 'Добавить в ленту';
  };
  const fillNames = () => {
    names.replaceChildren();
    for (const chat of chats().filter(isManualChat)) {
      const option = element('option');
      option.value = manualName(chat);
      names.append(option);
    }
  };
  const setOpen = (open) => {
    root.hidden = !open;
    if (open) {
      fillNames();
      const current = active();
      if (!nameInput.value.trim() && isManualChat(current)) nameInput.value = manualName(current);
      sync();
    }
    return open;
  };

  const addFiles = files => {
    const {accepted, skipped} = sortOutFiles(files, state.files);
    state.files.push(...accepted);
    say(skipped.length ? 'Пропущено: ' + skipped.join('; ') : '');
    sync();
    return accepted.length;
  };

  /** Uploads the files one by one, then creates the messages with one idempotent request. */
  async function post({chat, text, author, files}) {
    const uploads = [];
    for (const [index, file] of files.entries()) {
      toast(`Загрузка файла ${index + 1} из ${files.length}: ${file.name || 'без имени'}`);
      const reply = await api('/manual/uploads', {method: 'POST', raw: file, name: file.name || 'файл', validate: false});
      uploads.push(reply.upload.upload_id);
    }
    return api('/manual/messages', {method: 'POST', key: crypto.randomUUID(), validate: false,
      body: {chat, text: text || null, author: author || null, uploads}});
  }

  async function send() {
    if (state.busy) return;
    state.busy = true;
    sync();
    say('');
    try {
      const result = await post({chat: {name: nameInput.value.trim()}, text: textInput.value, author: authorInput.value, files: state.files});
      state.files = [];
      textInput.value = '';
      setOpen(false);
      await onAdded(result);
    } catch (error) {
      say(error?.message || 'Не удалось добавить сообщения.');
      notify(error);
    } finally {
      state.busy = false;
      sync();
    }
  }

  /** The quick path: straight into the open manual chat, no form. Returns true when it took the input. */
  async function quick({files = [], text = ''}) {
    const chat = active();
    if (!isManualChat(chat) || state.busy) return false;
    const {accepted, skipped} = sortOutFiles(files);
    if (skipped.length) notify('Пропущено: ' + skipped.join('; '));
    if (!accepted.length && !text.trim()) return skipped.length > 0;
    state.busy = true;
    try {
      const result = await post({chat: {id: chat.telegram_chat_id}, text, author: null, files: accepted});
      await onAdded(result);
    } catch (error) {
      notify(error);
    } finally {
      state.busy = false;
    }
    return true;
  }

  /** Files or text dropped anywhere on the feed: into the open WhatsApp chat, otherwise into the form. */
  async function take({files = [], text = ''}) {
    if (await quick({files, text})) return true;
    const open = setOpen(true);
    if (files.length) addFiles(files);
    if (text.trim() && !textInput.value.trim()) textInput.value = text.trim();
    if (open && !nameInput.value.trim()) { state.hint = true; say('Укажите чат WhatsApp и нажмите «Добавить в ленту».'); }
    sync();
    return true;
  }

  drop.addEventListener('click', () => picker.click?.());
  drop.addEventListener('keydown', event => { if (['Enter', ' '].includes(event.key)) { event.preventDefault?.(); picker.click?.(); } });
  picker.addEventListener('change', () => { addFiles([...(picker.files || [])]); picker.value = ''; });
  for (const input of [nameInput, textInput]) input.addEventListener('input', sync);
  drop.addEventListener('dragover', event => event.preventDefault?.());
  drop.addEventListener('drop', event => {
    // Files dropped on the zone only join the form; the feed-wide handler must not also add them.
    event.preventDefault?.();
    event.stopPropagation?.();
    addFiles([...(event.dataTransfer?.files || [])]);
  });

  return {element: root, open: () => setOpen(true), toggle: () => setOpen(root.hidden), close: () => setOpen(false), take, quick, isOpen: () => !root.hidden};
}
