/* Export of the requests of one local day as plain text: incoming payments first, then outgoing.
 * The service builds the text; the browser sends its local day as a UTC interval and its offset. */

const make = (tag, className, text) => {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
};

// The local calendar day as the half-open UTC interval [from, to) and minutes east of UTC.
export function dayQuery(day) {
  const [year, month, date] = day.split('-').map(Number);
  const start = new Date(year, month - 1, date), end = new Date(year, month - 1, date + 1);
  const params = new URLSearchParams({from: start.toISOString(), to: end.toISOString(), offset: String(-start.getTimezoneOffset())});
  return '/requests-export?' + params.toString();
}

export const exportFileName = day => `заявки-${day}.txt`;

// Renders the export of `day` into `box`; returns when the text is shown or the failure is reported.
export async function showRequestsExport(box, {api, day, notify, onClose}) {
  box.hidden = false;
  box.replaceChildren(make('p', 'muted', 'Готовлю выгрузку…'));
  let result;
  try { result = await api(dayQuery(day)); }
  catch (error) {
    box.replaceChildren(make('p', 'warning', 'Не удалось выгрузить заявки: ' + (error?.message || error)));
    return null;
  }
  const head = make('div', 'export-head');
  const [year, month, date] = day.split('-');
  head.append(make('strong', null, `Заявки за ${date}.${month}.${year}`),
    make('span', 'muted', `поступления: ${result.counts.receive_payment} · списания: ${result.counts.send_payment}`));
  const text = make('textarea', 'export-text');
  text.readOnly = true; text.value = result.text; text.rows = 18;
  text.setAttribute('aria-label', 'Текст выгрузки');
  const buttons = make('div', 'action-row');
  const copy = make('button', 'button-secondary', 'Копировать'); copy.type = 'button';
  copy.addEventListener('click', async () => {
    try { await navigator.clipboard.writeText(result.text); notify?.('Текст выгрузки скопирован'); }
    catch {
      // Without clipboard access (an embedded browser, no permission) the selected text is copied the old way.
      text.select?.();
      let copied = false;
      try { copied = document.execCommand?.('copy') === true; } catch { copied = false; }
      notify?.(copied ? 'Текст выгрузки скопирован' : 'Скопируйте выделенный текст вручную (Cmd+C)');
    }
  });
  const save = make('button', 'button-secondary', 'Скачать .txt'); save.type = 'button';
  save.addEventListener('click', () => {
    const url = URL.createObjectURL(new Blob([result.text], {type: 'text/plain;charset=utf-8'}));
    const link = make('a'); link.href = url; link.download = exportFileName(day);
    document.body.append(link); link.click(); link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  const close = make('button', 'button-text', 'Закрыть'); close.type = 'button';
  close.addEventListener('click', () => { box.hidden = true; box.replaceChildren(); onClose?.(); });
  buttons.append(copy, save, close);
  box.replaceChildren(head, text, buttons);
  return result;
}
