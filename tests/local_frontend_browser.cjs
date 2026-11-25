/* Synthetic browser path against the two local fixture servers. */
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const { existsSync } = require('node:fs');

const origin = process.env.LOCAL_BROWSER_ORIGIN;
if (!origin || !/^http:\/\/127\.0\.0\.1:\d+$/.test(origin)) throw new Error('LOCAL_BROWSER_ORIGIN must be an isolated loopback HTTP origin');
const password = process.env.LOCAL_BROWSER_PASSWORD || 'synthetic';
const configuredChrome = process.env.LOCAL_BROWSER_EXECUTABLE;
const macChrome = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const executablePath = configuredChrome || (existsSync(macChrome) ? macChrome : undefined);

async function main() {
  const browser = await chromium.launch({headless: true, ...(executablePath ? {executablePath} : {})});
  const page = await browser.newPage({viewport: {width: 1600, height: 1000}});
  const errors = [];
  const network = [];
  const external = [];
  await page.route('**/*', async route => {
    if (!route.request().url().startsWith(origin + '/')) {
      external.push(route.request().url());
      await route.abort();
    } else {
      await route.continue();
    }
  });
  page.on('pageerror', error => errors.push(error.message));
  const failed = [];
  page.on('response', async reply => { if (reply.status() >= 400 && reply.url().startsWith(origin)) failed.push(reply.status() + ' ' + reply.url().replace(origin, '') + ' ' + (await reply.text().catch(() => ''))); });
  page.on('request', request => {
    if (request.url().startsWith(origin + '/local/v1/')) {
      network.push({method: request.method(), url: request.url(), body: request.postData()});
    }
  });
  const shot = async name => { if (process.env.LOCAL_BROWSER_SHOTS) await page.screenshot({path: `${process.env.LOCAL_BROWSER_SHOTS}/${name}.png`}); };
  async function operation(button, method, segment) {
    const response = page.waitForResponse(reply =>
      reply.request().method() === method && reply.url().includes(segment), {timeout: 15000});
    await button.click();
    const reply = await response;
    let body;
    try { body = await reply.json(); } catch { body = null; }
    assert.ok(reply.ok(), `${method} ${segment} returned ${reply.status()} ${JSON.stringify(body)}`);
    return body;
  }
  try {
    const response = await page.goto(origin, {waitUntil:'domcontentloaded'});
    assert.equal(response.status(), 200);
    await page.locator('#password').fill(password);
    await operation(page.getByRole('button', {name:'Войти', exact:true}), 'POST', '/local/v1/login');
    await page.locator('.chat-item').first().waitFor({state:'visible'});
    // Synthetic messages are old; the feed opens on the current day by default.
    const allDays = page.getByRole('button', {name:'Все дни', exact:true});
    await allDays.click();
    const otherChat = page.locator('.chat-item').filter({has:page.locator('.chat-name').getByText('Другой вымышленный чат', {exact:true})});
    const otherMessage = page.locator('.message-card').filter({hasText:'Чужой исходник'});
    const createTask = page.getByRole('button', {name:'Разобрать', exact:true});
    await otherChat.click();
    await otherMessage.getByLabel('Выбрать сообщение', {exact:true}).check();
    const originalTask = await operation(createTask, 'POST', '/local/v1/tasks');
    await page.getByRole('button', {name:'Отложить задачу', exact:true}).waitFor({state:'visible'});
    await page.goto(origin, {waitUntil:'domcontentloaded'});
    await allDays.click();
    await otherChat.click();
    await otherMessage.getByLabel('Выбрать сообщение', {exact:true}).check();
    const overlap = page.waitForResponse(reply => reply.request().method() === 'POST' &&
      reply.url().endsWith('/local/v1/tasks') && reply.status() === 409);
    await createTask.click();
    const overlapBody = await (await overlap).json();
    assert.deepEqual(overlapBody.fields.conflicting_task_ids, [originalTask.task.id]);
    await operation(page.getByRole('button', {name:`Отложить задачу ${originalTask.task.id}`, exact:true}),
      'POST', '/disposition');
    const newTask = await operation(createTask, 'POST', '/local/v1/tasks');
    assert.notEqual(newTask.task.id, originalTask.task.id);
    await page.locator('.chat-item').filter({has:page.locator('.chat-name').getByText('Вымышленный чат', {exact:true})}).click();
    await page.locator('.message-card').first().waitFor({state:'visible'});

    const map = page.getByRole('button', {name:'Привязать', exact:true});
    if (await map.isVisible()) {
      await map.click();
      // The form first searches the portal for the archive chat's own name; the synthetic server chat is named differently.
      const showAll = page.getByRole('button', {name:'Показать все чаты', exact:true});
      await showAll.waitFor({state:'visible'});
      await showAll.click();
      const target = page.getByLabel('Чат приложения');
      await target.waitFor({state:'visible'});
      await page.waitForFunction(() => document.querySelectorAll('select[aria-label="Чат приложения"] option').length > 1);
      await target.selectOption({index:1});
      await operation(page.getByRole('button', {name:'Сохранить привязку', exact:true}), 'POST', '/local/v1/mappings');
      await page.getByText('Привязка сохранена.', {exact:true}).waitFor({state:'visible'});
    }
    const messages = page.locator('.message-card');
    assert.equal(await page.evaluate(() => Boolean(window.fixtureXss)), false, 'source content must be rendered as text');
    assert.equal(await messages.locator('img').count(), 0, 'source content must not create HTML elements');
    assert.ok(await messages.count() >= 3, 'fixture needs three synthetic messages');
    // "Copy" puts the origin line and the original text into the clipboard; captured here instead of the system clipboard.
    await page.evaluate(() => { window.copiedText = []; Object.defineProperty(navigator, 'clipboard', {configurable: true, value: {writeText: async text => { window.copiedText.push(text); }}}); });
    const copyCard = messages.filter({hasText: 'Условия источника'}).first();
    await copyCard.getByRole('button', {name: 'Копировать', exact: true}).click();
    await copyCard.getByRole('button', {name: 'Скопировано', exact: true}).waitFor({state: 'visible'});
    const copied = await page.evaluate(() => window.copiedText);
    assert.equal(copied.length, 1);
    assert.match(copied[0].split('\n')[0], /^«Вымышленный чат» — .+, \d\d\.\d\d\.\d{4} \d\d:\d\d.*:$/);
    assert.ok(copied[0].split('\n').slice(1).join('\n').includes('Условия источника'));
    await shot('0-feed');
    for (const text of ['Условия источника', 'Срок выдачи', 'Назначение платежа']) {
      await messages.filter({hasText: text}).getByLabel('Выбрать сообщение', {exact:true}).check();
    }
    const attachment = page.locator('.message-card').filter({has:page.locator('.attachment')}).first();
    await attachment.locator('.attachment input[type=checkbox]').check();
    const previewPath = await attachment.getByRole('link', {name:'Открыть', exact:true}).getAttribute('href');
    const preview = await page.request.get(origin + previewPath);
    assert.equal(preview.status(), 200);
    assert.equal(preview.headers()['content-type'], 'application/pdf');
    assert.match(preview.headers()['content-disposition'], /^inline;/);
    assert.ok((await page.locator('.selection-count').textContent()).includes('3 сообщений'));
    assert.ok((await page.locator('.selection-count').textContent()).includes('1 файлов'));
    // The optional parameters are a closed section of the selection bar.
    await page.locator('details.selection-params > summary').click();
    await page.getByLabel('Входящая ставка, %').fill('3.5');
    await page.getByLabel('Наценка, п.п.').fill('1');
    assert.equal(await page.getByLabel('Исходящая ставка, %').inputValue(), '4.5');
    await operation(page.getByRole('button', {name:'Разобрать', exact:true}), 'POST', '/local/v1/tasks');
    await page.getByRole('button', {name:'Добавить пустую заявку', exact:true}).waitFor({state:'visible'});
    await operation(page.getByRole('button', {name:'Добавить пустую заявку', exact:true}), 'POST', '/drafts');

    const form = page.locator('.card-form');
    await form.waitFor({state:'visible'});
    await form.locator('label', {hasText:'Тип заявки'}).locator('select').selectOption('company');
    await form.locator('[name="company.name"]').fill('Синтетическая компания');
    // The INN is required before a position can be prepared (the form refuses with «Заполните обязательные поля»).
    await form.locator('[name="company.inn"]').fill('0012345673');
    await form.locator('[name="bank.bik"]').fill('123456789');
    await form.locator('[name="bank.account"]').fill('40700000000000000007');
    await form.locator('[name="company.kpp"]').fill('001234567');
    // Unsaved operator edits: closing the task asks first; staying keeps the task and its input on the screen.
    const asked = [];
    page.once('dialog', dialog => { asked.push(dialog.message()); dialog.dismiss(); });
    await page.getByRole('button', {name:'Закрыть задачу', exact:true}).click();
    await page.waitForFunction(() => !document.querySelector('.task-close')?.disabled);
    assert.equal(asked.length, 1);
    assert.match(asked[0], /несохранённые правки/);
    assert.match(new URL(page.url()).pathname, /\/tasks\//);
    assert.equal(await form.locator('[name="company.name"]').inputValue(), 'Синтетическая компания');
    // A reload would lose them: the page asks the browser to confirm.
    assert.equal(await page.evaluate(() => !window.dispatchEvent(new Event('beforeunload', {cancelable: true}))), true);
    await form.locator('[name="company.ogrn"]').fill('0012345678906');
    assert.equal(await form.locator('[name="terms.source_rate"]').inputValue(), '3.5');
    assert.equal(await form.locator('[name="terms.final_rate"]').inputValue(), '4.5');
    await operation(form.getByRole('button', {name:'Сохранить изменения', exact:true}), 'PATCH', '/drafts/');
    await page.getByText('Изменения сохранены', {exact:true}).waitFor({state:'visible'});
    // A saved form folds into a summary; the card form is gone until «Изменить».
    await page.locator('.card-summary').waitFor({state:'visible'});
    assert.equal(await page.locator('form.card-form').count(), 0, 'the saved form is folded');

    // The summary says what comes next; the old intermediate steps are gone from the main path.
    await page.getByText('Следующий шаг — «Отправить на сервер».', {exact:true}).waitFor({state:'visible'});
    for (const name of ['Подготовить к записи', 'Файл проверен']) assert.equal(await page.getByRole('button', {name, exact:true}).count(), 0, name);
    await shot('1-saved');
    if (process.env.TRADING_DADATA_SMOKE === '1') {
      await page.locator('details.company-panel > summary').click();
      const companyPanel = page.locator('details.company-panel');
      await companyPanel.locator('input[placeholder="ИНН, ОГРН / ОГРНИП или название"]').fill('7707083893');
      const search = await operation(companyPanel.getByRole('button', {name:'Найти в DaData', exact:true}), 'POST', '/company-suggest');
      assert.equal(search.state, 'ok', 'DaData search');
      const candidate = companyPanel.locator('.company-result').filter({hasText:'773601001'}).first();
      await candidate.waitFor({state:'visible'});
      const reply = await operation(candidate.getByRole('button', {name:'Обновить из DaData', exact:true}), 'POST', '/company-details');
      assert.equal(reply.state, 'ok', 'DaData details');
      await candidate.locator('.company-details-table').first().waitFor({state:'visible'});
      const cached = await operation(candidate.getByRole('button', {name:'Сведения DaData', exact:true}), 'POST', '/company-details/saved');
      assert.ok(cached.items.length, 'DaData details saved');
      await candidate.locator('.company-details-meta').first().waitFor({state:'visible'});
    }

    // One action fills in the links, attaches the file, resolves the company and opens the confirmation.
    await operation(page.getByRole('button', {name:'Отправить на сервер', exact:true}), 'POST', '/links/apply');
    await page.getByRole('heading', {name:'Отправка на сервер'}).waitFor({state:'visible'});
    const submit = page.getByRole('button', {name:'Подтвердить и отправить', exact:true});
    try { await submit.waitFor({state:'visible', timeout:20000}); } catch (error) {
      console.error('[approval]', await page.locator('.approval-panel').innerText().catch(() => '?'));
      console.error('[failed]', failed.join('\n'));
      throw error;
    }
    await shot('2-confirm');
    const summaryText = await page.locator('.approval-summary').innerText();
    assert.match(summaryText, /В приложении\s+(будет создана новая|существующая, № \d+)/);
    const posted = path => network.filter(entry => entry.method === 'POST' && entry.url.includes(path));
    assert.equal(posted('/links/preview').length, 1);
    const linkChanges = JSON.parse(posted('/links/preview')[0].body).changes;
    assert.equal(linkChanges.filter(change => change.role === 'primary').length, 1, 'one primary message');
    assert.equal(linkChanges.filter(change => change.attachment_version_id).length, 1, 'the selected file is linked');
    assert.equal(posted('/attachment').length, 1, 'the linked file is attached');
    assert.equal(posted('/review').length, 0, 'no separate file review');
    assert.ok(network.some(entry => entry.url.includes('/existing-companies')), 'the company is looked up in the application');
    const rawProofs = page.locator('.approval-panel details > summary').filter({hasText:'Полное исходное сообщение'});
    assert.equal(await rawProofs.count(), 4);
    assert.equal(network.filter(entry => entry.method === 'POST' && entry.url.endsWith('/local/v1/submissions')).length, 0,
      'no submission is allowed before operator confirms');
    assert.equal(await page.locator('.approval-panel input[type=checkbox]').count(), 0, 'one confirmation, no checkbox');
    await operation(submit, 'POST', '/local/v1/submissions');
    await page.getByRole('heading', {name:'Результат записи'}).waitFor({state:'visible', timeout:20000});
    await page.getByText('Записано и сверено', {exact:true}).first().waitFor({state:'visible', timeout:30000});
    await page.getByText('Карточка, прочитанная с сервера', {exact:true}).waitFor({state:'visible'});
    assert.equal(network.filter(entry => entry.method === 'POST' && entry.url.endsWith('/local/v1/submissions')).length, 1);
    await shot('3-result');
    await page.reload({waitUntil:'domcontentloaded'});
    // A task with drafts opens full-screen; the record history lives in the regular layout behind «Свернуть».
    const collapse = page.getByRole('button', {name:'Свернуть', exact:true});
    await collapse.waitFor({state:'visible'});
    await collapse.click();
    await operation(page.getByRole('button', {name:'История записи', exact:true}), 'GET', '/local/v1/submissions?');
    await page.locator('#record-list button').filter({hasText:'Синтетическая компания'}).click();
    await page.getByRole('heading', {name:'Результат записи'}).waitFor({state:'visible'});
    await page.getByText('Карточка, прочитанная с сервера', {exact:true}).waitFor({state:'visible'});
    const saved = await operation(page.getByRole('button', {name:'Обновить состояние', exact:true}), 'GET', '/local/v1/submissions/');
    const savedTerms = saved.submission.positions[0].readback.card.terms;
    assert.deepEqual([savedTerms.source_rate, savedTerms.markup_pp, savedTerms.final_rate], ['3.5', '1', '4.5']);
    assert.equal(await page.evaluate(() => Boolean(window.fixtureXss)), false, 'raw source preview must remain text');
    if (process.env.LOCAL_BROWSER_SCREENSHOT) await page.screenshot({path: process.env.LOCAL_BROWSER_SCREENSHOT});
    await page.setViewportSize({width:390, height:844});
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth),
      true, 'mobile layout should not overflow the page horizontally');
    assert.deepEqual(errors, [], `browser errors: ${errors.join('; ')}`);
    assert.deepEqual(external, [], 'browser attempted external network access');
    assert.equal(network.filter(entry => entry.method === 'POST' && entry.url.endsWith('/analysis')).length, 0);
    console.log('Synthetic browser path passed from three messages and file to server readback');
  } finally {
    await browser.close();
  }
}
main().catch(error => {
  console.error(error.stack || error.message);
  process.exitCode = 1;
});
