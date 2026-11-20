'use strict';
const $ = id => document.getElementById(id);
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const show = (id, yes = true) => { $(id).hidden = !yes; };
const state = {csrf:'', chatMode:false, offerHistory:false, offerReview:false, offerCorrection:false, offerQueue:false, offerPrepare:false, offerSearch:false, offerEdit:false, offerFullEdit:false, offerCreate:false, offerPublicText:false, offerLifecycle:false, offerFileDownload:false, offerFileShare:false, offerFileUpload:false, chatRequest:0, historyRequest:0, reviewRequest:0, fileActions:new Map(), chats:[], tasks:[], chat:null, tab:'pending', type:'all', searchResults:null, searchRequest:0, taskRequest:0, sourceRequest:0, searchSelected:new Map(), selectionRevision:0, chooseRequest:0, searchQuery:'', groups:[], vatOptions:[], vatDrafts:new Map(), classificationDrafts:new Map(), commentDrafts:new Map(), clientFieldsDrafts:new Map(), reviewDrafts:new Map(), cardSaving:new Set(), cardConflicts:new Set(), cardCompare:new Set(), cardErrors:new Map(), invoiceDrafts:new Map(), typeDrafts:new Map(), companyDrafts:new Map(), companyVatDrafts:new Map(), markupDrafts:new Map(), sourceRateDrafts:new Map(), classificationConfirms:new Map(), cardSaved:new Set(), expandedCards:new Set(), queueCards:new Map(), selected:new Set(), block:null, createPending:false};
const reasonLabels = {reclassified_invoice_document_review:'Остался вопрос по файлу, ранее связанному со счётом',markup_not_agreed:'Наценка не согласована',rate_unit_unknown:'Единица ставки не указана',duration_unit_unknown:'Единица срока не указана',duration_range_review:'Диапазон срока требует проверки',duration_day_type_review:'Тип дней требует проверки',unsupported_structured_condition:'Сложные условия требуют проверки',color_provenance_review:'Светофор требует подтверждения на эту дату',company_vat_conflict:'Есть расхождение в НДС компании',source_missing_or_changed:'Исходное сообщение отсутствует или изменено',recipient_inactive:'Роль получателя снята',recipient_source_today:'Получатель сам прислал эту компанию',inactive:'Предложение снято',unrendered_fields_review:'Необходимо проверить условия',identity_review:'ИНН или идентичность не подтверждены',terms_review:'Условия или область их действия требуют проверки',rate_unknown:'Ставка не указана',multiple_sources_review:'Несколько источников: требуется сравнение условий',possible_identity_conflict_review:'Возможен конфликт идентичности компании',message_versions_review:'Есть версии исходного сообщения',invalid_field_provenance_review:'Не подтверждено происхождение поля',inn_unverified:'ИНН не подтверждён',already_sent:'Уже отправлено'};
const reviewReasonLabels={document_unverified:'Карточка не подтверждена',document_conflict:'Есть расхождение в карточке',document_missing_or_changed:'Файл отсутствует или изменился после сохранения',file_unavailable:'Файл недоступен; необходимо получить доступную копию',company_unresolved:'Не установлено, к какой компании относится файл',classification_review:'Неясно, является ли сообщение предложением или запросом'};
const searchUnknownLabels={vat_condition:'условие НДС предложения не установлено или противоречиво',invoice_review:'Счёт требует проверки',invoice_document_review:'Файл или данные счёта требуют проверки',possible_invoice_match_review:'Возможное совпадение счёта требует проверки',group:'группа неизвестна или указано «любые»',category:'назначение не указано',color:'светофор не подтверждён на эту дату',duration:'срок в календарных днях не установлен',rate:'ставка не указана',rate_comparability:'тип, основание или единица ставки не сопоставимы'};
const verificationLabels={verified:'подтверждено',unverified:'не подтверждено',pending:'не подтверждено',conflict:'есть расхождение',rejected:'есть расхождение',unknown:'не подтверждено'};
const innStatusText = t => t.inn_status==='unverified' && t.inn ? 'ИНН указан; внешняя проверка не зафиксирована' : t.inn_status==='missing' ? 'ИНН не указан' : 'ИНН: '+(verificationLabels[t.inn_status]||'статус не указан');
const platformLabel = p => ({telegram:'Telegram',whatsapp:'WhatsApp'})[p] || 'Мессенджер не указан';
const labels = {pending:'Ожидает отправки',review:'Требует проверки',sent:'Отправлено',excluded:'Исключено',removed:'Снято'};
function notice(message, error=false) { const n=$('notice'); n.textContent=message; n.className='notice'+(error?' error':''); n.hidden=!message; }
function leaveChatSession(){
 if(state.offerEdit){clearCardDrafts();state.cardSaving.clear();}
 if(state.offerCreate)$('create-offer').disabled=false;
 if(state.offerLifecycle)$('withdrawn-offers').disabled=false;
 state.createPending=false;
 state.fileActions.clear();
 state.csrf='';state.chatRequest++;state.taskRequest++;state.historyRequest++;state.reviewRequest++;state.chats=[];state.chat=null;
 state.tasks=[];state.queueCards.clear();state.selected.clear();state.block=null;
 state.searchRequest++;state.sourceRequest++;state.searchResults=null;state.expandedCards.clear();
 $('modal-root').innerHTML='';$('overview').innerHTML='';$('queue').innerHTML='';$('history-results').innerHTML='';$('review-results').innerHTML='';$('search-results').innerHTML='';
 show('app-view',false);show('logout',false);show('login-view');
}
function unknownWriteResult(){
 return Object.assign(new Error('Результат записи неизвестен. Проверьте данные на сервере.'), {unknownWrite:true});
}
async function api(path, options={}) {
  const requestCsrf=state.csrf;
  const headers = {'Accept':'application/json', ...(options.body ? {'Content-Type':'application/json'} : {}), ...(state.csrf ? {'X-CSRF-Token':state.csrf} : {})};
  const write = options.method === 'POST';
  let response;
  try {
    response = await fetch(path, {...options, headers:{...headers,...options.headers}});
  } catch {
    if (write) throw unknownWriteResult();
    throw new Error('Нет связи с локальным сервером.');
  }
  let data;
  try { data = await response.json(); } catch { data = null; }
  if (!response.ok) {
    if(response.status===401&&path!=='/api/login'&&state.chatMode&&requestCsrf&&state.csrf===requestCsrf){
      leaveChatSession();
      notice('Сессия истекла. Войдите снова.',true);
    }
    if (write && response.status >= 500) throw unknownWriteResult();
    const error = new Error(data?.error || `Ошибка сервера (${response.status}).`);
    error.status = response.status;
    throw error;
  }
  if (!data || typeof data !== 'object' || Array.isArray(data) ||
      (write && !validWriteResponse(path, data))) {
    if (write) throw unknownWriteResult();
    throw new Error('Сервер вернул неполный или повреждённый ответ.');
  }
  return data;
}
function validWriteResponse(path, data) {
  const card = path.match(/^\/api\/terms\/(\d+)\/card$/);
  const validItem = id => data.item?.term_id === id &&
    typeof data.item.version === 'string' && data.item.version.length > 0;
  if (card) return validItem(Number(card[1]));
  if (path === '/api/offers/create') {
    return Number.isSafeInteger(data.term_id) && data.term_id > 0 && validItem(data.term_id);
  }
  if (/^\/api\/blocks\/\d+\/send$/.test(path)) {
    return Array.isArray(data.send_ids) && data.send_ids.length > 0 &&
      data.send_ids.every(id => Number.isSafeInteger(id) && id > 0) && data.id === data.send_ids[0];
  }
  if (/^\/api\/terms\/\d+\/documents$/.test(path)) {
    return Array.isArray(data.documents) && data.documents.length > 0 && Boolean(data.version);
  }
  if (/^\/api\/terms\/\d+\/documents\/\d+\/share$/.test(path)) {
    return Number.isSafeInteger(data.document_id) && typeof data.selected === 'boolean';
  }
  const publicText = path.match(/^\/api\/terms\/(\d+)\/public-text$/);
  if (publicText && state.offerPublicText) {
    return data.term_id===Number(publicText[1]) && typeof data.version==='string' && Boolean(data.version) &&
      Number.isSafeInteger(data.revision) && data.revision>0 && typeof data.text==='string' &&
      typeof data.preview==='string' && typeof data.stale==='boolean' && Array.isArray(data.warnings) &&
      typeof data.generated_signal==='boolean';
  }
  if (/^\/api\/terms\/\d+\/lifecycle$/.test(path)) {
    return Number.isSafeInteger(data.term_id) && typeof data.active === 'boolean';
  }
  if (/^\/api\/terms\/\d+\/public-text$/.test(path)) {
    return Number.isSafeInteger(data.term_id) && typeof data.version === 'string' &&
      typeof data.text === 'string' && Number.isSafeInteger(data.revision);
  }
  switch (path) {
    case '/api/login': return data.authenticated === true && typeof data.csrf === 'string';
    case '/api/logout': return data.authenticated === false;
    case '/api/chat': return Number.isSafeInteger(data.chat_id) && typeof data.created === 'boolean';
    case '/api/chat-platform': return Number.isSafeInteger(data.chat_id) && Object.hasOwn(data, 'platform');
    case '/api/chat-visibility': return Number.isSafeInteger(data.chat_id) && typeof data.hidden === 'boolean';
    case '/api/recipient': return Number.isSafeInteger(data.chat_id) && typeof data.recipient === 'boolean';
    case '/api/correction': return Number.isSafeInteger(data.correction_id);
    case '/api/blocks': return Number.isSafeInteger(data.id) && typeof data.version === 'string' && typeof data.text === 'string';
    case '/api/common-preview': return typeof data.text === 'string' && Array.isArray(data.term_ids);
    default: return false;
  }
}
const post=(path,body)=>api(path,{method:'POST',body:JSON.stringify(body)});
async function postOfferLifecycle(id,payload){
 const verify=state.offerLifecycle;
 const result=await post(`/api/terms/${encodeURIComponent(id)}/lifecycle`,payload);
 if(verify&&(result.term_id!==Number(id)||result.active!==(payload.action==='reopen')))throw unknownWriteResult();
 return result;
}
function localDate(){const d=new Date();return `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`;}
function display(value, fallback='не указан'){if(value===null||value===undefined||value==='')return fallback;if(Array.isArray(value))return value.map(v=>display(v,'')).filter(Boolean).join(', ')||fallback;if(typeof value==='object')return Object.entries(value).map(([k,v])=>`${k}: ${display(v)}`).join('; ')||fallback;return String(value);}
function normalized(s){return ({waiting:'pending',ready:'pending',needs_review:'review',sent:'sent',excluded:'excluded',withdrawn:'removed',removed:'removed'})[s]||s;}
function setLoading(element, text='Загрузка…'){element.innerHTML=`<div class="empty" role="status">${esc(text)}</div>`;}
function setSessionMode(session){
 state.chatMode=session.mode==='postgres-chats';
 state.offerHistory=state.chatMode&&session.offer_history===true;
 state.offerReview=state.chatMode&&session.offer_review===true;
 state.offerCorrection=state.offerHistory&&session.offer_correction===true;
 state.offerQueue=state.chatMode&&session.offer_queue===true;
 state.offerPrepare=state.offerQueue&&session.offer_prepare===true;
 state.offerConfirm=state.offerPrepare&&session.offer_confirm===true;
 state.offerSearch=state.chatMode&&session.offer_search===true;
 state.offerCommonPreview=state.offerSearch&&session.offer_common_preview===true;
 state.offerFullEdit=state.offerSearch&&session.offer_full_edit===true;
 state.offerEdit=state.offerFullEdit||state.offerSearch&&session.offer_edit===true;
 state.offerCreate=state.offerSearch&&session.offer_create===true;
 state.offerPublicText=state.offerSearch&&session.offer_public_text===true;
 state.offerLifecycle=state.offerEdit&&session.offer_lifecycle===true;
 state.offerFileDownload=state.offerSearch&&session.offer_file_download===true;
 state.offerFileShare=state.offerSearch&&session.offer_file_share===true;
 state.offerFileUpload=state.offerSearch&&session.offer_file_upload===true;
}
async function boot(){
  $('date').value=localDate();
  try { const s=await api('/api/session'); state.csrf=s.csrf||''; setSessionMode(s); if(s.authenticated || s.logged_in || s.authenticated===undefined && s.csrf){await enter();} else {if(state.offerEdit)clearCardDrafts();show('login-view');} }
  catch(e){notice(e.message,true);show('login-view');}
}
const cardDraftFields = [
  'clientFieldsDrafts', 'vatDrafts', 'classificationDrafts', 'classificationConfirms',
  'commentDrafts', 'reviewDrafts', 'invoiceDrafts', 'typeDrafts', 'companyDrafts',
  'companyVatDrafts', 'markupDrafts', 'sourceRateDrafts',
];
const cardDraftStorage = () => state.offerEdit?'trading-pg-card-drafts':'trading-card-drafts';
let draftSession;
async function restoreCardDrafts() {
  if (!state.csrf) return;
  const csrf=state.csrf;
  try {
    const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(csrf));
    if(state.csrf!==csrf)return;
    draftSession = Array.from(new Uint8Array(digest)).join(',');
    const saved = JSON.parse(sessionStorage.getItem(cardDraftStorage()));
    if (saved?.session !== draftSession) {
      sessionStorage.removeItem(cardDraftStorage());
      return;
    }
    for (const field of cardDraftFields) {
      for (const [key, value] of saved.fields[field] || []) {
        state[field].set(key, value);
        state.cardConflicts.add(key);
      }
    }
    if (saved.date) $('date').value = saved.date;
  } catch { /* Storage is optional in private or restricted browsers. */ }
}
function persistCardDrafts() {
  if (!draftSession) return;
  try {
    const fields = Object.fromEntries(cardDraftFields.map(field => [field, [...state[field]]]));
    if (Object.values(fields).some(entries => entries.length)) {
      sessionStorage.setItem(cardDraftStorage(), JSON.stringify({session:draftSession, date:$('date').value, fields}));
    } else sessionStorage.removeItem(cardDraftStorage());
  } catch { /* Keep the current in-memory drafts. */ }
}
function clearCardDrafts() {
  draftSession = undefined;
  for (const field of cardDraftFields) state[field].clear();
  state.cardConflicts.clear();
  state.cardErrors.clear();
  state.cardCompare.clear();
  state.cardSaved.clear();
  try { sessionStorage.removeItem(cardDraftStorage()); } catch {}
}
async function enter(){
 show('login-view',false);show('app-view');show('logout');
 for(const id of ['workspace-heading','workspace-context','workspace-nav'])show(id,!state.chatMode||state.offerSearch);
 show('nav-review',!state.chatMode||state.offerReview);
 show('nav-history',!state.chatMode||state.offerHistory);
 show('withdrawn-offers',!state.chatMode||state.offerLifecycle);
 show('create-offer',!state.chatMode||state.offerCreate);
 if(state.offerSearch){
  $('workspace-intro').textContent=state.offerFullEdit?(
   state.offerCreate?'Создавайте и редактируйте предложения.':'Редактируйте условия и реквизиты предложений.'
  ):state.offerEdit?'Можно изменить назначение, цену, выдачу и НДС предложения.':'Предложения доступны для просмотра.';
 }
 if(state.chatMode&&!state.offerSearch){
  for(const id of ['search-view','review-view','history-view'])show(id,false);
  show('chats-view');
  await loadChats();
  return;
 }
 if(!state.chatMode||state.offerEdit)await restoreCardDrafts();
 try{const data=await api('/api/product-groups');state.groups=data.groups||[];$('filter-group').innerHTML='<option value="">Все группы</option>'+state.groups.map(g=>`<option value="${esc(g)}">${esc(g)}</option>`).join('');}catch(e){notice('Не удалось загрузить справочник товарных групп: '+e.message,true);}
 if(state.chatMode&&!state.csrf)return;
 try{const data=await api('/api/vat-options');state.vatOptions=data.values||[];$('filter-vat').innerHTML='<option value="">Все условия</option>'+state.vatOptions.map(v=>`<option value="${esc(v)}">${esc(v)}</option>`).join('');}catch(e){notice('Не удалось загрузить условия НДС: '+e.message,true);}
 if(state.chatMode&&!state.csrf)return;
 await $('nav-search').onclick();
}
async function loadChats(){
 const request=++state.chatRequest;
 state.taskRequest++;state.chat=null;state.selected.clear();show('overview');show('queue',false);setLoading($('overview'));notice('');
 try{
  const directory=state.chatMode&&!state.offerQueue;
  const path=directory?'/api/chat-directory':`/api/chats?date=${encodeURIComponent($('date').value)}`;
  const data=await api(path);
  if(request!==state.chatRequest)return false;
  if(state.chatMode&&!Array.isArray(data.chats))throw new Error('Сервер вернул неполный каталог чатов.');
  state.chats=data.chats||[];state.loadedAt=stamp();
  if(directory)renderChatDirectory();else renderChats(data);
  return true;
 }catch(e){
  if(request!==state.chatRequest)return false;
  if(state.chatMode){state.chats=[];renderChatDirectory(false);}else $('overview').innerHTML='';
  notice(e.message,true);
  return false;
 }
}
function renderChatDirectory(loaded=true){
 const active=state.chats.filter(chat=>!chat.hidden);
 const rows=active.map(chat=>`<div class="role-row"><strong>${esc(chat.name)}</strong><span>${esc(platformLabel(chat.platform))} · ${chat.recipient?'Получатель назначен':'Не получатель'}</span></div>`).join('');
 $('overview').innerHTML=`<div class="section-heading"><h1>Чаты и получатели</h1><div><button class="secondary" id="refresh-chats" type="button">Обновить</button>${loaded?' <button class="primary" id="manage-chats" type="button">Управление чатами</button>':''}</div></div>${loaded?(rows||'<div class="empty">Активных чатов пока нет.</div>'):''}`;
 $('refresh-chats').onclick=loadChats;
 if(loaded)$('manage-chats').onclick=()=>manageChats();
}
function stamp(){return new Date().toLocaleString('ru-RU',{dateStyle:'short',timeStyle:'medium'});}
function confirmationText(c){if(!c)return 'не подтверждено';const kind=({user:'подтверждено пользователем',document_or_external:'подтверждено по указанному документу или источнику',unspecified:'основание подтверждения не уточнено'})[c.kind]||'основание подтверждения не уточнено';return [kind,c.source,c.at,c.reason].filter(Boolean).join(' · ');}
function renderChats(data){const recipients=state.chats.filter(c=>c.recipient&&!c.hidden); const cards=recipients.map(c=>`<button class="chat-card" data-chat="${esc(c.id)}"><div class="chat-head"><span class="chat-icon" aria-hidden="true">${esc(Array.from(c.name||'?')[0].toUpperCase())}</span><span class="arrow" aria-hidden="true">↗</span></div><div class="chat-name">${esc(c.name)}</div><p class="helper">${esc(platformLabel(c.platform))}</p><div class="counts"><span><b>${esc(c.counts?.pending??0)}</b>ожидают</span><span><b>${esc(c.counts?.review??0)}</b>на проверке</span><span><b>${esc(c.counts?.sent??0)}</b>отправлено</span></div></button>`).join('');
 const inactive=state.chats.filter(c=>!c.recipient&&!c.hidden);const inactiveCards=inactive.map(c=>`<button class="chat-card" data-chat="${esc(c.id)}"><div class="chat-head"><span class="chat-icon" aria-hidden="true">${esc(Array.from(c.name||'?')[0].toUpperCase())}</span><span class="arrow" aria-hidden="true">↗</span></div><div class="chat-name">${esc(c.name)}</div><p class="helper">${esc(platformLabel(c.platform))}</p><div class="muted">Не назначен получателем · просмотр истории задач</div></button>`).join('');
 const past=(data.past_dates||[]).map(p=>`<button class="link-button" data-date="${esc(p.date)}">${esc(p.date)} · ${esc(p.count)}</button>`).join(' &nbsp; ');
 $('overview').innerHTML=`<div class="section-heading"><div><div class="eyebrow">Получатели</div><h2>Чаты на выбранный день</h2><p class="muted">Счётчики показывают варианты задач. Обновлено: ${esc(state.loadedAt)}.</p></div><div><button class="primary icon-button" id="add-chat" type="button" aria-label="Добавить чат" title="Добавить чат"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg></button> <button class="secondary" id="refresh-chats">Обновить</button> <button class="secondary" id="manage-chats">Управление чатами</button></div></div>${cards?`<div class="grid">${cards}</div>`:'<div class="empty"><strong>Получатели не назначены</strong>Добавьте чат и назначьте его получателем в управлении чатами.</div>'}${inactiveCards?`<div class="section-heading search-heading"><div><h3>Чаты без роли получателя</h3><p class="helper">Просмотр прежних задач; подготовка новых передач недоступна.</p></div></div><div class="grid">${inactiveCards}</div>`:''}${past?`<div class="past"><strong>Незавершённые задачи прошлых дат</strong><div>${past}</div></div>`:''}`;
 $('refresh-chats').onclick=loadChats;$('add-chat').onclick=()=>manageChats(false,true);$('manage-chats').onclick=()=>manageChats();$('overview').querySelectorAll('[data-chat]').forEach(b=>b.onclick=()=>openChat(b.dataset.chat));$('overview').querySelectorAll('[data-date]').forEach(b=>b.onclick=()=>{$('date').value=b.dataset.date;loadChats();});}
let chatMutationPending=false;
function manageChats(showHidden=false,creating=false){
 if(chatMutationPending)return;
 const rows=state.chats.filter(c=>!!c.hidden===showHidden).map(c=>`<div class="role-row"><span><strong>${esc(c.name)}</strong><small>${esc(platformLabel(c.platform))} · ${c.recipient?'Получатель назначен':'Не получатель'}</small><label for="platform-${esc(c.id)}">Мессенджер</label><select id="platform-${esc(c.id)}" data-platform="${esc(c.id)}"><option value="" disabled ${!c.platform?'selected':''}>Не указан</option><option value="telegram" ${c.platform==='telegram'?'selected':''}>Telegram</option><option value="whatsapp" ${c.platform==='whatsapp'?'selected':''}>WhatsApp</option></select></span><div class="chat-role-actions"><button class="secondary" data-role="${esc(c.id)}" data-enabled="${c.recipient?'false':'true'}">${c.recipient?'Снять роль':'Назначить'}</button> <button class="secondary" data-visibility="${esc(c.id)}" data-hidden="${c.hidden?'false':'true'}">${c.hidden?'Показать':'Скрыть'}</button></div></div>`).join('');
 const close=modal('Чаты и получатели',`<p class="muted">Мессенджер помогает найти чат; роль получателя назначается отдельно.</p><details class="chat-create" ${creating?'open':''}><summary>Добавить чат</summary><div class="field"><label for="new-chat">Название нового чата</label><input id="new-chat" autocomplete="off"><label for="new-platform">Мессенджер</label><select id="new-platform"><option value="">Выберите мессенджер</option><option value="telegram">Telegram</option><option value="whatsapp">WhatsApp</option></select><button class="secondary" id="create-chat">Добавить чат</button><p class="helper">Новый чат не становится получателем автоматически.</p></div></details><button type="button" class="secondary" id="toggle-hidden">${showHidden?'Показать активные':'Показать скрытые'}</button><div id="role-error" class="notice error" role="alert" hidden></div><div>${rows||`<p class="helper">${showHidden?'Скрытых чатов нет.':'Чатов пока нет.'}</p>`}</div>`,`<button class="secondary" id="role-close">Закрыть</button>`);
 const dialog=$('modal-root').firstElementChild;
 const csrf=state.csrf;
 const active=()=>document.getElementById('role-error')&&$('modal-root').firstElementChild===dialog;
 const error=e=>{if(active()){$('role-error').textContent=e.message;show('role-error');}};
 const createButton=$('create-chat'),toggleButton=$('toggle-hidden');
 const platformSelects=$('modal-root').querySelectorAll('[data-platform]');
 const roleButtons=$('modal-root').querySelectorAll('[data-role]');
 const visibilityButtons=$('modal-root').querySelectorAll('[data-visibility]');
 const controls=[createButton,toggleButton,...platformSelects,...roleButtons,...visibilityButtons];
 const duplicate=hidden=>new Error(hidden?'Такой чат скрыт. Откройте скрытые и восстановите его.':'Чат с таким названием уже существует.');
 async function save(path,data){
  if(chatMutationPending||!active())return;
  chatMutationPending=true;
  controls.forEach(control=>{control.disabled=true;});
  let updated, reopen=false;
  try{
   updated=await post(path,data);
   if(state.csrf!==csrf)return;
   reopen=active();
   if(reopen)close();
   if(!await loadChats())return;
  }catch(e){error(e);return;}
  finally{
   chatMutationPending=false;
   controls.forEach(control=>{control.disabled=false;});
  }
  if(!reopen||state.csrf!==csrf||$('modal-root').firstElementChild)return;
  const creatingChat=path==='/api/chat';
  manageChats(creatingChat?false:showHidden);
  if(creatingChat){
   if(updated.created)notice('Чат добавлен. Роль получателя можно назначить отдельно.');
   else {$('role-error').textContent=duplicate(updated.hidden).message;show('role-error');}
  }
 }
 $('role-close').onclick=close;
 toggleButton.onclick=()=>{if(!chatMutationPending){close();manageChats(!showHidden);}};
 createButton.onclick=async()=>{
  if(chatMutationPending)return;
  const name=$('new-chat').value.trim(),platform=$('new-platform').value;
  if(!name||!platform){error(new Error('Введите название чата и выберите мессенджер.'));return;}
  const existing=state.chats.find(c=>c.name===name);
  if(existing){error(duplicate(existing.hidden));return;}
  await save('/api/chat',{name,platform});
 };
 platformSelects.forEach(select=>select.onchange=()=>{
  if(!select.value){error(new Error('Выберите Telegram или WhatsApp.'));return;}
  return save('/api/chat-platform',{chat_id:Number(select.dataset.platform),platform:select.value,
   reason:'Уточнение пользователя в локальном интерфейсе'});
 });
 roleButtons.forEach(button=>button.onclick=()=>save('/api/recipient',{
  chat_id:Number(button.dataset.role),enabled:button.dataset.enabled==='true',reason:'Решение пользователя в локальном интерфейсе',
 }));
 visibilityButtons.forEach(button=>button.onclick=()=>save('/api/chat-visibility',{
  chat_id:Number(button.dataset.visibility),hidden:button.dataset.hidden==='true',
 }));
}
async function openChat(id){state.chat=state.chats.find(c=>String(c.id)===String(id));state.selected.clear();state.tab='pending';state.type='all';show('overview',false);show('queue');await loadTasks();}
function queueVisible(chat){return Boolean(chat&&state.chat===chat&&!$('chats-view').hidden&&!$('queue').hidden);}
async function loadTasks(refresh=false){
 const request=++state.taskRequest, previous=state.tasks, chat=state.chat, date=$('date').value;
 const current=()=>request===state.taskRequest&&state.chat===chat&&$('date').value===date;
 if(!refresh)setLoading($('queue'));
 try{
  const data=await api(`/api/tasks?date=${encodeURIComponent(date)}&chat_id=${encodeURIComponent(chat.id)}`);
  if(!current())return false;
  const cards=await api(`/api/search?${new URLSearchParams({date})}`);
  if(!current())return false;
  if(state.offerQueue&&(!Array.isArray(data.tasks)||!Array.isArray(cards.results)))throw new Error('Сервер вернул неполную очередь.');
  state.tasks=data.tasks||[];
  state.queueCards=new Map((cards.results||[]).map(t=>[String(t.term_id),t]));
  for(const item of state.queueCards.values()){
   const key=item.date+':'+item.term_id;
   if(state.fileActions.get(key)?.pending===false)state.fileActions.delete(key);
  }
  state.coverage=data.coverage;state.loadedAt=stamp();
  if(refresh){
   const changed=[],unavailable=[];
   for(const id of state.selected){
    const old=previous.find(t=>String(t.id)===id), next=state.tasks.find(t=>String(t.id)===id);
    if(!next||normalized(next.status)!=='pending'){state.selected.delete(id);unavailable.push(old?.company||id);}
    else if(old?.version!==next.version){state.selected.delete(id);changed.push(next.company);}
   }
   notice([changed.length?'Изменились выбранные позиции: '+changed.join(', ')+'. Они сняты с выбора; проверьте условия и выберите заново.':'',
    unavailable.length?'Больше недоступны для выбора: '+unavailable.join(', ')+'. Они сняты с выбора.':''].filter(Boolean).join(' '));
  }
  renderQueue();
  return true;
 }catch(e){
  if(!current())return false;
  if(!refresh){$('queue').innerHTML='<button class="back" id="back">← Все чаты</button>';$('back').onclick=loadChats;}
  notice(e.message,true);
  return false;
 }
}

const offerType = t => t.offer_type || 'company';
const typeLabel = t => offerType(t)==='invoice'?'Оплата счёта':offerType(t)==='company'?'Компания':'Тип не указан';
const matchesType = (t, type) => type==='all' || offerType(t)===type;
function invoiceSummary(t){if(offerType(t)!=='invoice')return '';const i=t.invoice||{};const amount=i.amount===null||i.amount===undefined||i.amount===''?'не указана':`${i.amount}${i.currency?' '+i.currency:' (валюта не указана)'}`;return `<div class="invoice-info"><strong>Счёт № ${esc(display(i.number,'не указан'))} · дата ${esc(display(i.date,'не указана'))}</strong><div class="facts"><div class="fact"><span>Предмет счёта</span><strong>${esc(display(i.subject))}</strong></div><div class="fact"><span>Сумма счёта</span><strong>${esc(amount)}</strong></div><div class="fact"><span>Файл счёта</span><strong>${esc((t.documents||[]).filter(d=>d.classification==='invoice').map(d=>display(d.name||d.filename||d.id)).join('; ')||'не указан')}</strong></div></div></div>`;}
function documentList(docs, selectable=false, readOnly=false){return (docs||[]).map(d=>{const name=d.name||d.filename||'Документ';const kind=d.classification==='invoice'?'Файл счёта':d.classification==='company'?'Документ компании':d.classification==='legacy'?'Документ компании':display(d.classification,'Тип не указан');const status=verificationLabels[d.status||d.verification_status]||display(d.status||d.verification_status,'Статус не указан');return `<li class="file-item">${selectable?`<label class="file-share"><input type="checkbox" data-file-share="${esc(d.id)}" ${d.share_selected?'checked':''} ${!d.share_selected&&(d.intact!==true||!['verified','unverified'].includes(d.status||d.verification_status))?'disabled':''} aria-label="Для отправки: ${esc(name)}"> Для отправки</label>`:''}<span class="file-name">${d.intact!==true?`${esc(name)} <span class="file-unavailable">недоступен</span>`:readOnly?(typeof d.share_url==='string'&&d.share_url.slice(0,8).toLowerCase()==='https://'?`<a href="${esc(d.share_url)}" download>${esc(name)}</a>`:esc(name)):`<a href="/api/documents/${encodeURIComponent(d.id)}" download>${esc(name)}</a>`}</span>${selectable&&d.share_selected&&!d.share_url?'<span class="file-unavailable">Ссылка пока недоступна: публичный адрес файлов не настроен.</span>':''}<details class="file-info"><summary aria-label="Информация о файле ${esc(name)}">ⓘ</summary><div class="file-info-content"><p>${esc(kind)}</p><p>${esc(status)}</p><p>${esc(confirmationText(d.confirmation))}</p>${d.uploaded_by_user?`<p>Добавлен пользователем${d.uploaded_at?' · '+esc(d.uploaded_at):''}</p>`:''}${d.version?`<p>Версия ${esc(d.version)}</p>`:''}</div></details></li>`;}).join('');}
function taskDocs(docs){if(!docs?.length)return 'Карточка не найдена в загруженных данных';return docs.map(d=>`${display(d.name||d.filename||d.id)} — ${verificationLabels[d.status||d.verification_status]||'статус не указан'}`).join('; ');}
function classificationEditor(t,scope){
 const id=String(t.term_id), key=t.date+':'+id, draft=state.classificationDrafts.get(key), groups=draft?.groups||t.terms?.groups||[], rawColor=t.terms?.color??t.color??'', normalizedColor=({green:'green',yellow:'yellow',red:'red','зелёный':'green','зеленый':'green','зелёная':'green','зеленая':'green','жёлтый':'yellow','желтый':'yellow','жёлтая':'yellow','желтая':'yellow','красный':'red','красная':'red'})[String(rawColor).toLowerCase()]||'', color=draft?(draft.color??''):normalizedColor, obsolete=[...new Set([...(Array.isArray(t.terms?.groups)?t.terms.groups:[]),...(draft?.groups||[])])].filter(g=>!state.groups.includes(g));
 const colors=[['green','🟢 Зелёный'],['yellow','🟡 Жёлтый'],['red','🔴 Красный'],['','⚪ Не указан']];
 return `<div class="classification" data-classification-editor="${esc(id)}"><p class="helper">Сохранённый светофор: ${esc(({green:'зелёный',yellow:'жёлтый',red:'красный'})[normalizedColor]||display(rawColor,'не указан'))} · ${esc(display(t.terms?.color_date,'дата не указана'))} · ${esc(display(t.terms?.color_source,'источник не указан'))}</p><div class="classification-row"><label for="signal-${esc(scope)}-${esc(id)}">Светофор</label><select id="signal-${esc(scope)}-${esc(id)}" data-classification-color>${colors.map(([value,label])=>`<option value="${value}" ${color===value?'selected':''}>${label}</option>`).join('')}</select>${(t.unknown||[]).includes('color')&&normalizedColor?'<button type="button" class="secondary" data-color-confirm>Подтвердить цвет</button>':''}<div class="classification-details">${state.cardCompare.has(key)?`<p class="helper card-compare"><strong>Текущие группы на сервере:</strong> ${esc(display(t.terms?.groups,'не указаны'))}. Сверьте их с вашими отметками.</p>`:''}<p class="helper">Метки относятся к варианту на ${esc(t.date)}; не подтверждают пригодность каждого товара или внешнюю проверку.</p><fieldset><legend>Выберите группы</legend><div class="classification-groups">${state.groups.map(g=>`<label><input type="checkbox" data-group value="${esc(g)}" ${groups.includes(g)?'checked':''}> ${esc(g)}</label>`).join('')}${obsolete.map(g=>`<label><input type="checkbox" data-group value="${esc(g)}" ${groups.includes(g)?'checked':''}> ${esc(g)} (нет в текущем справочнике)</label>`).join('')}</div>${obsolete.length?'<p class="helper">При изменении групп снимите устаревшие метки. При изменении только цвета они сохранятся.</p>':''}</fieldset>${t.groups_stale?`<button type="button" class="secondary" data-classification-confirm ${!t.version?'disabled':''}>Подтвердить выбранные группы</button>`:''}</div></div><input type="checkbox" data-color-changed ${draft?.color_changed?'checked':''} hidden>${t.groups_stale?'<p class="reasons">Назначение изменилось. Проверьте товарные группы и подтвердите выбранные.</p>':''}<p class="classification-error reasons" role="alert" hidden></p></div>`;
}
function vatEditor(t,scope){
 const id=String(t.term_id), key=t.date+':'+id, condition=t.vat_condition||{}, draft=state.vatDrafts.get(key), value=draft??condition.value??'';
 const status=({explicit:'выбрано пользователем',inferred:'из исходных условий',unknown:'не указано',conflict:'есть расхождение — проверьте исходные условия'})[condition.status]||'не установлено';
 return `<div class="vat-editor" data-vat-editor="${esc(id)}"><label for="vat-${esc(scope)}-${esc(id)}">Условия НДС предложения</label><p class="helper">Текущее значение: <strong>${esc(condition.value||'не установлено')}</strong> · ${esc(status)}</p><select id="vat-${esc(scope)}-${esc(id)}" data-vat-select><option value="" ${value===''?'selected':''} ${condition.value?'disabled':''}>Выберите условие</option>${state.vatOptions.map(v=>`<option value="${esc(v)}" ${value===v?'selected':''}>${esc(v)}</option>`).join('')}</select><p class="reasons" data-vat-error role="alert" hidden></p></div>`;
}
function offerFiles(t,readOnly=false){
 const download=!readOnly||state.offerFileDownload;
 const share=!readOnly||state.offerFileShare, upload=!readOnly||state.offerFileUpload;
 const docs=documentList(t.documents,share,!download), ids=new Set((t.documents||[]).map(d=>String(d.id)));
 const companyDocs=documentList((t.company_documents||[]).filter(d=>!ids.has(String(d.id))),false,!download);
 if(!docs&&!companyDocs&&!upload)return '';
 const help=share&&(docs||companyDocs)?'<details class="file-help"><summary aria-label="Информация о ссылках на файлы">ⓘ</summary><p class="helper">Для ссылки отметьте доступный файл без расхождений. Отметка не подтверждает проверку файла; снятие отключает ссылку.</p></details>':'';
 const add=upload?`<details class="file-add"><summary>＋ Добавить файлы</summary><div class="file-upload"><label>Выберите файлы<input type="file" multiple data-file-input></label><button type="button" class="secondary" data-file-upload>Загрузить</button></div><p class="helper">До 10 файлов, каждый до 10 МиБ, вместе до 20 МиБ.${offerType(t)==='invoice'?' Файлы будут прикреплены к счёту.':' Файлы будут прикреплены к компании.'}</p></details>`:'';
 return `<section class="offer-files" ${share||upload?`data-files="${esc(t.term_id)}"`:''} aria-label="Файлы предложения">${help}${docs?`<ul class="file-list">${docs}</ul>`:''}${companyDocs?`<details class="other-files"><summary>Другие файлы компании</summary><ul class="file-list">${companyDocs}</ul></details>`:''}${add}${share||upload?'<p class="file-status helper" role="status" aria-live="polite"></p>':''}</section>`;
}
function readFileBase64(file){return new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(String(reader.result).split(',',2)[1]);reader.onerror=()=>reject(new Error(`Не удалось прочитать файл «${file.name}».`));reader.readAsDataURL(file);});}
async function postOfferDocumentFiles(termId,payload){
 const verify=state.offerFileUpload;
 const result=await post(`/api/terms/${encodeURIComponent(termId)}/documents`,payload);
 if(verify){
  const ids=result.documents.map(file=>file?.document_id);
  if(typeof result.version!=='string'||!result.version||ids.length!==payload.files.length||
   ids.some(id=>!Number.isSafeInteger(id)||id<=0)||new Set(ids).size!==ids.length)throw unknownWriteResult();
 }
 return result;
}
function bindOfferFiles(results, root=$('search-results')){
 const postgres=state.offerSearch;
 const inQueue=root===$('queue'), chat=state.chat;
 root.querySelectorAll('[data-files]').forEach(section=>{
  const item=results.find(t=>String(t.term_id)===section.dataset.files);
  if(!item)return;
  const picker=section.querySelector('[data-file-input]'), button=section.querySelector('[data-file-upload]');
  const status=section.querySelector('.file-status'), shares=[...section.querySelectorAll('[data-file-share]')];
  const key=item.date+':'+item.term_id, fileControls=[...shares,picker,button].filter(Boolean);

  const fileAction=()=>postgres?state.fileActions.get(key):null;
  function lockControls(action,controls){
   for(const element of controls){
    if(action.pending&&!action.controls.has(element))action.controls.set(element,element.disabled);
    element.disabled=true;
   }
  }

  const active=fileAction();
  if(active){
   lockControls(active,fileControls);
   if(active.pending)active.status=status;
   status.textContent=active.message;
  }

  async function write(operation, start, apply, onError){
   if(fileAction())return;
   const csrf=state.csrf, date=item.date;
   let generation=state.searchRequest, blocked='', message='';
   const sameSession=()=>!postgres||state.csrf===csrf;
   const current=()=>sameSession()&&(!postgres||(generation===state.searchRequest&&date===$('date').value
    &&(inQueue?queueVisible(chat):!$('search-view').hidden)));
   if(!current())return;
   const action={pending:true,message:start,controls:new Map(),status};
   if(postgres)state.fileActions.set(key,action);
   lockControls(action,postgres?fileControls:operation);
   status.textContent=start;
   try{
    message=await apply(current);
    if(!current())return;
    const refreshing=refreshCards();
    generation=state.searchRequest;
    const refreshed=await refreshing;
    if(!current())return;
    if(refreshed)savedNotice(message);
    else{
     const details=$('notice').hidden?'':' '+$('notice').textContent;
     notice(message+' Обновите список.'+details,true);
     blocked='Обновите список перед повтором.';
    }
   }catch(e){
    if(e.status===409||e.unknownWrite)blocked='Обновите список перед повтором.';
    if(!current())return;
    status.textContent=onError(e)+(postgres&&blocked?' '+blocked:'');
    if(!section.isConnected)notice(status.textContent,true);
   }finally{
    if(postgres&&message&&!current())blocked='Обновите список, чтобы сверить изменения.';
    const keepBlocked=postgres&&sameSession()&&Boolean(blocked);
    if(postgres&&state.fileActions.get(key)===action){
     if(keepBlocked){
      action.pending=false;
      action.message=blocked;
     }else state.fileActions.delete(key);
    }
    for(const [element,wasDisabled] of action.controls){
     if(!element.dataset.refreshFailed)element.disabled=keepBlocked||wasDisabled;
    }
    if(action.status!==status)action.status.textContent=keepBlocked?blocked:'';
    action.controls.clear();
    delete action.status;
   }
  }

  for(const toggle of shares)toggle.onchange=async()=>{
   const selected=toggle.checked, documentId=Number(toggle.dataset.fileShare);
   if(postgres&&(toggle.disabled||fileAction())){toggle.checked=!selected;return;}
   await write([toggle],'Сохраняем выбор файла…',async()=>{
    const result=await post(`/api/terms/${encodeURIComponent(item.term_id)}/documents/${encodeURIComponent(documentId)}/share`,{selected});
    if(postgres&&(result.term_id!==item.term_id||result.document_id!==documentId||result.selected!==selected
     ||(result.url!==null&&typeof result.url!=='string')))throw unknownWriteResult();
    if(!selected)return 'Отметка снята, ссылка отключена.';
    if(!result.url)return 'Файл отмечен для отправки. Ссылка пока недоступна: публичный адрес файлов не настроен.';
    return postgres?'Файл отмечен для отправки.':'Файл отмечен для отправки. Ссылка будет включена в текст выбранного предложения.';
   },error=>{toggle.checked=!selected;return 'Не удалось сохранить выбор файла: '+error.message;});
  };

  if(button)button.onclick=async()=>{
   if(postgres&&(button.disabled||fileAction()))return;
   const files=[...picker.files], date=item.date;
   if(!files.length){status.textContent='Выберите хотя бы один файл.';return;}
   if(files.length>10||files.some(f=>f.size>10*1024*1024)||files.reduce((n,f)=>n+f.size,0)>20*1024*1024){status.textContent='Превышен предел: не более 10 файлов, по 10 МиБ каждый и 20 МиБ вместе.';return;}
   if(!item.version||date!==$('date').value){status.textContent='Дата или версия предложения изменились. Обновите список.';return;}
   await write([button,picker],'Загружаем файлы…',async current=>{
    const payload=await Promise.all(files.map(async file=>({name:file.name,data:await readFileBase64(file)})));
    if(!current())return '';
    await postOfferDocumentFiles(item.term_id,{date,version:item.version,files:payload});
    return `Загружено файлов: ${files.length}. Файлы требуют проверки.`;
   },error=>'Не удалось загрузить файлы: '+error.message+(error.status===409?' Данные изменились.':' Выбранные файлы сохранены в поле; проверьте результат перед повтором.'));
  };
 });
}
function acceptSearchResults(data){
 state.searchResults=data;
 if(Array.isArray(data.results)){
  for(const [key,action] of state.fileActions)if(!action.pending)state.fileActions.delete(key);
 }
}
async function refreshCards(target){
 const date=$('date').value, request=++state.searchRequest;notice('');let failed=false, targetLoaded=false;const messages=[];
 if(state.searchResults&&state.searchControls===searchControls()){
  try{
   const query=state.searchQuery;
   const controls=state.searchControls;
   const data=await api(`/api/search?${query}`);
   if(request!==state.searchRequest||controls!==searchControls())return false;
   if(!Array.isArray(data.results))throw new Error('Неполный ответ поиска.');
   const fresh=new Map(data.results.map(t=>[String(t.term_id),t]));
   const candidate=target&&fresh.get(String(target.term_id));
   if(candidate?.date===target?.date&&candidate?.version)targetLoaded=true;
   const changed=[];
   for(const [id,old] of state.searchSelected){const item=fresh.get(id);if(!item||item.version!==old.version){state.searchSelected.delete(id);changed.push(old.company||id);}else state.searchSelected.set(id,item);}
   acceptSearchResults(data);state.selectionRevision++;renderSearch();
   if(changed.length)messages.push('Изменившиеся или недоступные предложения сняты с выбора: '+changed.join(', ')+'.');
  }catch(e){if(state.offerEdit&&request!==state.searchRequest)return false;failed=true;messages.push('Не удалось обновить поиск: '+e.message);}
 }
 if(state.chat&&!$('chats-view').hidden&&!$('queue').hidden&&date===$('date').value){
  if(!await loadTasks(true)){failed=true;messages.push('Не удалось обновить очередь: '+$('notice').textContent);}
  else {
   const candidate=target&&state.queueCards.get(String(target.term_id));
   if(candidate?.date===target?.date&&candidate?.version&&state.tasks.some(t=>t.term_id===target.term_id))targetLoaded=true;
   if(!$('notice').hidden)messages.push($('notice').textContent);
  }
 }
 if(failed){
  document.querySelectorAll('#search-results [data-review], #search-results [data-review-clear], #search-results [data-card-save], #search-results [data-client-fields-save], #search-results [data-vat-save], #search-results [data-classification-save], #search-results [data-classification-confirm], #search-results [data-file-upload], #search-results [data-file-share], #search-results [data-public-text], #queue [data-review], #queue [data-review-clear], #queue [data-card-save], #queue [data-client-fields-save], #queue [data-vat-save], #queue [data-classification-save], #queue [data-classification-confirm], #queue [data-file-upload], #queue [data-file-share], #queue [data-public-text]').forEach(button=>{button.disabled=true;button.dataset.refreshFailed='true';});
  messages.push('Обновите список, прежде чем продолжить редактирование.');
 }
 if(target&&!targetLoaded)messages.push('Карточка не найдена в обновлённых данных. Ваш ввод сохранён.');
 notice(messages.join(' '),failed||Boolean(target&&!targetLoaded));
 return !failed&&(!target||targetLoaded);
}
function savedNotice(message){notice(message+(!$('notice').hidden?' '+$('notice').textContent:''),$('notice').classList.contains('error'));}
function reviewEditor(t){
 const review=t.operator_review||{}, key=t.date+':'+t.term_id, accepted=state.reviewDrafts.has(key)?state.reviewDrafts.get(key):review.accepted&&!review.stale;
 return `<div class="review-editor"><label class="check-row"><input type="checkbox" data-review="${esc(t.term_id)}" ${accepted?'checked':''}> Проверено</label><p class="helper">${review.accepted&&!review.stale?'Проверено пользователем'+(review.at?' · '+esc(review.at):''):review.stale?'Проверка устарела после изменения данных; проверьте и отметьте заново':'Не проверено'}.</p>${review.stale?'<button type="button" class="secondary" data-review-clear>Отменить прежнюю отметку</button>':''}<p class="reasons" data-review-error role="alert" hidden></p></div>`;
}
function commentEditor(t){
 const id=String(t.term_id), key=t.date+':'+id, value=state.commentDrafts.get(key)??t.client_comment?.text??'';
 return `<div class="field comment-details" data-comment-editor="${esc(id)}"><label>Комментарий для клиента<textarea data-comment-text maxlength="20000" rows="2">${esc(value)}</textarea></label>${state.commentDrafts.has(key)?`<p class="helper" style="white-space:pre-wrap">Сохранённый комментарий: ${esc(display(t.client_comment?.text,'пусто'))}</p>`:''}<p class="reasons" data-comment-error role="alert" hidden></p></div>`;
}
const deliveryOptions=['День в день','Следующий день','Через день','3 - 4 дня'];
function clientFieldValue(t, key, fallback){return Object.prototype.hasOwnProperty.call(t.client_fields||{},key)?t.client_fields[key]:fallback;}
function bankKeyStatus(bik,account){
 bik=String(bik??'').trim();account=String(account??'').trim();
 if(!/^[0-9]{9}$/.test(bik)||!/^[0-9]{20}$/.test(account))return 'unchecked';
 if(!/^(405|406|407|408)/.test(account))return 'unsupported';
 const digits=bik.slice(-3)+account,weights=[7,1,3];
 return [...digits].reduce((sum,digit,i)=>sum+Number(digit)*weights[i%3],0)%10===0?'valid':'invalid';
}
const bankKeyText=status=>({valid:'сошёлся',invalid:'не сошёлся',unchecked:'не проверен',unsupported:'не проверяется этим алгоритмом'})[status]||'не проверен';
function bankDraftValues(t){const draft=state.clientFieldsDrafts.get(t.date+':'+t.term_id)||{};return ['bik','account'].map(name=>Object.prototype.hasOwnProperty.call(draft,name)?draft[name]:display(clientFieldValue(t,name,null),''));}
function bankBrief(bik,account){return `${bik?`<span><b>БИК:</b> ${esc(bik)}</span>`:''}${account?`<span><b>Р/С:</b> ${esc(account)}</span>`:''}<span><b>Ключ счёта кредитной организации:</b> ${esc(bankKeyText(bankKeyStatus(bik,account)))}</span>`;}
function clientFieldsEditor(t, limited=false){
 const id=String(t.term_id),key=t.date+':'+id,terms=t.terms||{},draft=state.clientFieldsDrafts.get(key)||{},subject=clientFieldValue(t,'subject',terms.purpose??terms.purposes??terms.assignment??terms.category??t.invoice?.subject??null),rate=clientFieldValue(t,'final_rate',t.final_rate??terms.recipient_rate??terms.final_rate??terms.price??null),delivery=clientFieldValue(t,'delivery',terms.delivery??terms.delivery_time??terms.duration_text??terms.duration??terms.term??null),bik=clientFieldValue(t,'bik',null),account=clientFieldValue(t,'account',null);
 const subjectValue=Object.prototype.hasOwnProperty.call(draft,'subject')?draft.subject:display(subject,''),rateValue=Object.prototype.hasOwnProperty.call(draft,'final_rate')?draft.final_rate:display(rate,''),deliveryValue=Object.prototype.hasOwnProperty.call(draft,'delivery')?draft.delivery:'__unchanged',bikValue=Object.prototype.hasOwnProperty.call(draft,'bik')?draft.bik:display(bik,''),accountValue=Object.prototype.hasOwnProperty.call(draft,'account')?draft.account:display(account,'');
 return `<div class="client-fields-editor" data-client-fields-editor="${esc(id)}"><div class="client-fields-grid"><label>Назначение<input data-client-field="subject" maxlength="1000" value="${esc(subjectValue)}"></label><label>Цена для передачи, %<input data-client-field="final_rate" type="text" inputmode="decimal" value="${esc(rateValue)}" placeholder="Не согласована"></label><label>Выдача<select data-client-field="delivery"><option value="__unchanged" ${deliveryValue==='__unchanged'?'selected':''}>Текущая: ${esc(display(delivery))}</option>${deliveryOptions.map(v=>`<option value="${esc(v)}" ${deliveryValue===v?'selected':''}>${esc(v)}</option>`).join('')}<option value="" ${deliveryValue===''?'selected':''}>Очистить срок</option></select></label>${limited?'':`<label>БИК<input data-client-field="bik" type="text" inputmode="numeric" value="${esc(bikValue)}"></label><label>Р/С<input data-client-field="account" type="text" inputmode="numeric" value="${esc(accountValue)}"></label>`}</div>${limited?'':`<p class="helper" data-bank-editor-status role="status">Ключ счёта кредитной организации: ${esc(bankKeyText(bankKeyStatus(bikValue,accountValue)))}. Для счёта в Банке России применяется другой порядок. Проверка не подтверждает существование счёта или его принадлежность.</p>`}${state.cardCompare.has(key)?`<p class="helper card-compare"><strong>Текущие значения сервера:</strong> назначение — ${esc(display(subject,'не указано'))}; цена для передачи — ${esc(display(rate,'не указана'))}; ${limited?`выдача — ${esc(display(delivery,'не указана'))}`:`БИК — ${esc(display(bik,'не указан'))}; Р/С — ${esc(display(account,'не указан'))}`}. Значения учитывают исходные данные, если отдельное клиентское поле не задано. Сверьте их с вашим вводом.</p>`:''}<p class="reasons" data-client-fields-error role="alert" hidden></p></div>`;
}
function offerTypeEditor(t){const type=state.typeDrafts.get(t.date+':'+t.term_id)||offerType(t);return `<div class="offer-type-editor"><label>Тип предложения <select data-offer-type><option value="company" ${type==='company'?'selected':''}>Компания</option><option value="invoice" ${type==='invoice'?'selected':''}>Оплата счёта</option></select></label> </div>`;}
function markupEditor(t){const key=t.date+':'+t.term_id,value=state.markupDrafts.has(key)?state.markupDrafts.get(key):display(t.markup,''),source=state.sourceRateDrafts.has(key)?state.sourceRateDrafts.get(key):display(t.terms?.rate,''),hasRate=source.trim()!=='',hasOverride=Object.prototype.hasOwnProperty.call(t.client_fields||{},'final_rate');return `<div class="markup-editor"><div class="client-fields-grid"><label>Исходная ставка, %<input data-source-rate inputmode="decimal" value="${esc(source)}" placeholder="Не указана"></label><label>Наценка, п.п.<input data-markup inputmode="decimal" value="${esc(value)}" ${hasRate?'':'disabled'} placeholder="Не согласована"></label></div><p class="helper" data-markup-hint>${!hasRate?'Для наценки нужна исходная ставка источника.':hasOverride?'Цена для передачи задана вручную и имеет приоритет над расчётом с наценкой.':'Наценка прибавляется к исходной ставке источника.'}</p></div>`;}
function companyEditor(t){const key=t.date+':'+t.term_id,draft=state.companyDrafts.get(key)||{},vat=state.companyVatDrafts.get(key)??t.company_vat?.value??'не указан',name=Object.prototype.hasOwnProperty.call(draft,'name')?draft.name:t.company||'',inn=Object.prototype.hasOwnProperty.call(draft,'inn')?draft.inn:t.inn||'';return `<div class="company-editor"><h3>Компания</h3><p class="helper">Изменения компании применятся ко всем её предложениям. При изменении названия или ИНН потребуется повторная проверка документов.</p><div class="client-fields-grid"><label>Название компании<input data-company-field="name" maxlength="500" value="${esc(name)}"></label><label>ИНН<input data-company-field="inn" inputmode="numeric" value="${esc(inn)}"></label><label>НДС компании<select data-company-vat>${!state.vatOptions.includes(vat)?`<option value="${esc(vat)}">${esc(vat)}</option>`:''}${state.vatOptions.map(v=>`<option value="${esc(v)}" ${v===vat?'selected':''}>${esc(v)}</option>`).join('')}</select></label></div></div>`;}
function invoiceEditor(t){const key=t.date+':'+t.term_id,draft=state.invoiceDrafts.get(key)||{},type=state.typeDrafts.get(key)||offerType(t);if(type!=='invoice'&&!Object.keys(draft).length)return '';const invoice=t.invoice||{};const fields=[['number','Номер','text'],['date','Дата счёта','date'],['amount','Сумма','text'],['currency','Валюта','text'],['due_date','Оплатить до','date'],['subject','Предмет счёта','text'],['vat','НДС счёта','text'],['description','Описание','text']];return `<div class="invoice-editor"><h3>Данные счёта</h3><div class="client-fields-grid">${fields.map(([key,label,type])=>`<label>${esc(label)}<input type="${type}" data-invoice-field="${esc(key)}" value="${esc(Object.prototype.hasOwnProperty.call(draft,key)?draft[key]:display(invoice[key],''))}"></label>`).join('')}</div></div>`;}
function hasUnsavedCardChanges(){return state.createPending||[state.clientFieldsDrafts,state.vatDrafts,state.classificationDrafts,state.commentDrafts,state.reviewDrafts,state.invoiceDrafts,state.typeDrafts,state.companyDrafts,state.companyVatDrafts,state.markupDrafts,state.sourceRateDrafts].some(map=>map.size>0)||state.cardSaving.size>0;}
function canDismissCreate(){return !state.createPending;}
function warnUnsavedCards(event){if(hasUnsavedCardChanges()){event.preventDefault();event.returnValue='';}}
function cardHasDraft(key){return state.clientFieldsDrafts.has(key)&&Object.keys(state.clientFieldsDrafts.get(key)).length>0||state.vatDrafts.has(key)||state.classificationDrafts.has(key)||state.commentDrafts.has(key)||state.reviewDrafts.has(key)||state.invoiceDrafts.has(key)||state.typeDrafts.has(key)||state.companyDrafts.has(key)||state.companyVatDrafts.has(key)||state.markupDrafts.has(key)||state.sourceRateDrafts.has(key);}
function cardSaveEditor(t,hideWithdraw=false){const key=t.date+':'+t.term_id;return `<div class="card-save">${hideWithdraw?'':`<button type="button" class="secondary" data-offer-withdraw ${state.offerLifecycle&&state.cardSaving.has(key)?'disabled':''}>Снять предложение</button> `}<button type="button" class="primary" data-card-save="${esc(t.term_id)}" ${!t.version||!cardHasDraft(key)||state.cardSaving.has(key)||state.cardConflicts.has(key)?'disabled':''}>OK</button> <span data-card-status class="helper" role="status">${state.cardSaving.has(key)?'Сохраняем…':state.cardConflicts.has(key)?'Данные изменились. Ваш ввод сохранён; обновите данные и сверьте изменения.':cardHasDraft(key)?'Есть несохранённые изменения':state.cardSaved.has(key)?'Сохранено':''}</span><button type="button" class="secondary" data-card-refresh ${state.cardConflicts.has(key)?'':'hidden'}>Обновить данные</button><p class="reasons" data-card-error role="alert" ${state.cardErrors.has(key)?'':'hidden'}>${esc(state.cardErrors.get(key)||'')}</p></div>`;}
function bindCardDisclosure(root){
 root.querySelectorAll('[data-card-details]').forEach(details=>details.ontoggle=()=>{details.open?state.expandedCards.add(details.dataset.cardDetails):state.expandedCards.delete(details.dataset.cardDetails);});
}
function bindPublicText(root,results){
 root.querySelectorAll('[data-public-text]').forEach(b=>b.onclick=()=>publicTextEditor(results.find(t=>String(t.term_id)===b.dataset.publicText)));
}
function bindCardEditors(root,results,limited=false){
 const postgres=state.offerSearch;
 const inQueue=root===$('queue'), chat=state.chat;
 const visible=()=>inQueue?queueVisible(chat):!$('search-view').hidden;
 if(!postgres||state.offerFileShare||state.offerFileUpload)bindOfferFiles(results,root);
 bindCardDisclosure(root);
 bindPublicText(root,results);
 root.querySelectorAll('[data-card-edit]').forEach(editor=>{const item=results.find(t=>String(t.term_id)===editor.dataset.cardEdit);if(!item)return;const id=String(item.term_id),key=item.date+':'+id,save=editor.querySelector('[data-card-save]'),status=editor.querySelector('[data-card-status]'),error=editor.querySelector('[data-card-error]');
  const withdraw=editor.querySelector('[data-offer-withdraw]');
  if(withdraw)withdraw.onclick=async()=>{
   if(postgres&&(withdraw.disabled||state.cardSaving.has(key)))return;
   if(cardHasDraft(key)){
    error.textContent='Сначала сохраните или отмените изменения карточки.';
    error.hidden=false;
    return;
   }
   if(!window.confirm('Снять предложение? Его можно будет восстановить в списке снятых.'))return;
   const csrf=state.csrf;
   let generation=state.searchRequest, requiresRefresh=false;
   const sameSession=()=>!postgres||state.csrf===csrf;
   const current=()=>sameSession()&&(!postgres||(generation===state.searchRequest&&visible()));
   const locked=postgres?controls().map(control=>[control,control.disabled]):[];
   for(const [control] of locked)control.disabled=true;
   if(postgres)state.cardSaving.add(key);
   withdraw.disabled=true;
   try{
    await postOfferLifecycle(id,{
     date:item.date,version:item.version,action:'withdraw',reason:'Снято пользователем в кабинете',
     public_revision:item.public_text?.revision??null,comment_revision:item.client_comment?.revision??null,
     review_revision:item.operator_review?.revision??null,
    });
    if(!current())return;
    state.searchSelected.delete(id);
    const refreshing=refreshCards();
    generation=state.searchRequest;
    const refreshed=await refreshing;
    if(!current())return;
    if(refreshed)savedNotice('Предложение снято.');
    else{
     const details=postgres&&!$('notice').hidden?' '+$('notice').textContent:'';
     notice('Предложение снято; обновите список.'+details,true);
    }
   }catch(e){
    if(!current())return;
    requiresRefresh=postgres&&(e.status===409||e.unknownWrite);
    error.textContent=e.message+(requiresRefresh?' Обновите список перед повтором.':'');
    error.hidden=false;
    if(!postgres)withdraw.disabled=false;
   }finally{
    if(postgres&&sameSession()){
     state.cardSaving.delete(key);
     for(const [control,wasDisabled] of locked)control.disabled=wasDisabled;
     if(!requiresRefresh)withdraw.disabled=false;
    }
   }
  };
  const typeSelect=editor.querySelector('[data-offer-type]'),invoiceInputs=[...editor.querySelectorAll('[data-invoice-field]')].filter(input=>input.dataset.invoiceField);

  const controls=()=>[...editor.querySelectorAll('[data-client-field], [data-company-field], [data-company-vat], [data-source-rate], [data-markup], [data-invoice-field], [data-offer-type], [data-vat-select], [data-group], [data-classification-color], [data-color-confirm], [data-classification-confirm], [data-comment-text], [data-review], [data-review-clear]')];
  if(state.cardSaving.has(key))controls().forEach(c=>c.disabled=true);
  const dirty=()=>{persistCardDrafts();state.cardSaved.delete(key);state.cardErrors.delete(key);error.hidden=true;status.textContent=state.cardConflicts.has(key)?'Данные изменились. Ваш ввод сохранён; обновите данные и сверьте изменения.':cardHasDraft(key)?'Есть несохранённые изменения':'';save.disabled=!item.version||!cardHasDraft(key)||state.cardConflicts.has(key)||state.cardSaving.has(key);const summary=editor.closest?.('.task-main')?.querySelector('[data-summary-status]');if(summary)summary.textContent=state.cardConflicts.has(key)?'Данные изменились; сверьте ваш ввод':cardHasDraft(key)?'Есть несохранённые изменения':'';};
  const terms=item.terms||{}, baseline={subject:display(clientFieldValue(item,'subject',terms.purpose??terms.purposes??terms.assignment??terms.category??item.invoice?.subject??null),''),final_rate:display(clientFieldValue(item,'final_rate',item.final_rate??terms.recipient_rate??terms.final_rate??terms.price??null),''),delivery:display(clientFieldValue(item,'delivery',terms.delivery??terms.delivery_time??terms.duration_text??terms.duration??terms.term??null),''),bik:display(clientFieldValue(item,'bik',null),''),account:display(clientFieldValue(item,'account',null),'')};
  editor.querySelectorAll('[data-client-field]').forEach(input=>{const change=()=>{const draft=state.clientFieldsDrafts.get(key)||{},name=input.dataset.clientField,value=input.value;if(value==='__unchanged'||value.trim()===baseline[name].trim())delete draft[name];else draft[name]=value;if(Object.keys(draft).length)state.clientFieldsDrafts.set(key,draft);else state.clientFieldsDrafts.delete(key);if(name==='bik'||name==='account'){const [bik,account]=bankDraftValues(item),brief=editor.querySelector('[data-bank-brief]'),bankStatus=editor.querySelector('[data-bank-editor-status]');if(brief)brief.innerHTML=bankBrief(bik,account);if(bankStatus)bankStatus.textContent='Ключ счёта кредитной организации: '+bankKeyText(bankKeyStatus(bik,account))+'. Для счёта в Банке России применяется другой порядок. Проверка не подтверждает существование счёта или его принадлежность.';}dirty();};input.oninput=change;input.onchange=change;});
  const sourceRate=editor.querySelector('[data-source-rate]');if(sourceRate)sourceRate.oninput=()=>{if(sourceRate.value.trim()===display(item.terms?.rate,'').trim())state.sourceRateDrafts.delete(key);else state.sourceRateDrafts.set(key,sourceRate.value);const markup=editor.querySelector('[data-markup]'),hint=editor.querySelector('[data-markup-hint]');if(markup)markup.disabled=!sourceRate.value.trim();if(hint)hint.textContent=!sourceRate.value.trim()?'Для наценки нужна исходная ставка источника.':Object.prototype.hasOwnProperty.call(item.client_fields||{},'final_rate')?'Цена для передачи задана вручную и имеет приоритет над расчётом с наценкой.':'Наценка прибавляется к исходной ставке источника.';dirty();};
  const markup=editor.querySelector('[data-markup]');if(markup)markup.oninput=()=>{if(markup.value.trim()===display(item.markup,'').trim())state.markupDrafts.delete(key);else state.markupDrafts.set(key,markup.value);dirty();};
  const companyInputs=[...editor.querySelectorAll('[data-company-field]')].filter(input=>input.dataset.companyField),companyVat=editor.querySelector('[data-company-vat]');
  companyInputs.forEach(input=>input.oninput=()=>{const draft={};companyInputs.forEach(field=>{if(field.value.trim()!==display(field.dataset.companyField==='name'?item.company:item.inn,'').trim())draft[field.dataset.companyField]=field.value;});if(Object.keys(draft).length)state.companyDrafts.set(key,draft);else state.companyDrafts.delete(key);dirty();});
  if(companyVat)companyVat.onchange=()=>{if(companyVat.value===(item.company_vat?.value||'не указан'))state.companyVatDrafts.delete(key);else state.companyVatDrafts.set(key,companyVat.value);dirty();};
  if(typeSelect)typeSelect.onchange=()=>{if(typeSelect.value===offerType(item))state.typeDrafts.delete(key);else state.typeDrafts.set(key,typeSelect.value);dirty();if(!$('search-view').hidden)renderSearch();if(!$('queue').hidden)renderQueue();};
  invoiceInputs.forEach(input=>input.oninput=()=>{const draft={};invoiceInputs.forEach(field=>{if(field.value.trim()!==display(item.invoice?.[field.dataset.invoiceField],'').trim())draft[field.dataset.invoiceField]=field.value;});if(Object.keys(draft).length)state.invoiceDrafts.set(key,draft);else state.invoiceDrafts.delete(key);dirty();});
  editor.querySelector('[data-vat-select]').onchange=e=>{if(e.target.value===(item.vat_condition?.value||''))state.vatDrafts.delete(key);else if(e.target.value)state.vatDrafts.set(key,e.target.value);else state.vatDrafts.delete(key);dirty();};
  if(!limited){
  const classification=editor.querySelector('.classification'),originalGroups=Array.isArray(terms.groups)?terms.groups:[],rawColor=terms.color??item.color??'',originalColor=({green:'green',yellow:'yellow',red:'red','зелёный':'green','зеленый':'green','зелёная':'green','зеленая':'green','жёлтый':'yellow','желтый':'yellow','жёлтая':'yellow','желтая':'yellow','красный':'red','красная':'red'})[String(rawColor).toLowerCase()]||'', confirms=state.classificationConfirms.get(key)||{groups:false,color:false};
  const readClassification=()=>{const groups=[...classification.querySelectorAll('[data-group]:checked')].map(x=>x.value),color=classification.querySelector('[data-classification-color]').value;return {groups_changed:confirms.groups||JSON.stringify([...groups].sort())!==JSON.stringify([...originalGroups].sort()),groups,color:color||null,color_changed:confirms.color||color!==originalColor};};
  const updateClassification=()=>{const draft=readClassification();if(draft.groups_changed||draft.color_changed)state.classificationDrafts.set(key,draft);else state.classificationDrafts.delete(key);dirty();};
  classification.onchange=updateClassification;
  const colorConfirm=classification.querySelector('[data-color-confirm]');if(colorConfirm)colorConfirm.onclick=()=>{confirms.color=true;state.classificationConfirms.set(key,confirms);updateClassification();};
  const groupConfirm=classification.querySelector('[data-classification-confirm]');if(groupConfirm)groupConfirm.onclick=()=>{confirms.groups=true;state.classificationConfirms.set(key,confirms);updateClassification();};
  editor.querySelector('[data-comment-text]').oninput=e=>{if(e.target.value===(item.client_comment?.text||''))state.commentDrafts.delete(key);else state.commentDrafts.set(key,e.target.value);dirty();};
  const review=editor.querySelector('[data-review]'),originalReview=!!(item.operator_review?.accepted&&!item.operator_review?.stale);review.onchange=()=>{if(review.checked===originalReview)state.reviewDrafts.delete(key);else state.reviewDrafts.set(key,review.checked);dirty();};
  const clear=editor.querySelector('[data-review-clear]');if(clear)clear.onclick=()=>{review.checked=false;state.reviewDrafts.set(key,false);dirty();};
  }
  editor.querySelector('[data-card-refresh]').onclick=async()=>{if(!await refreshCards(item))return;state.cardConflicts.delete(key);state.cardErrors.delete(key);state.cardCompare.add(key);if(!$('search-view').hidden)renderSearch();if(queueVisible(chat))renderQueue();notice('Данные обновлены. Сверьте сохранённые значения с вашим вводом и нажмите OK.');};
  save.onclick=async()=>{if(postgres&&save.disabled)return;const csrf=state.csrf, sameSession=()=>!postgres||state.csrf===csrf;
   let generation=state.searchRequest;
   const currentView=()=>!postgres||(generation===state.searchRequest&&visible());
   const changes={}, fields=Object.entries(state.clientFieldsDrafts.get(key)||{}).filter(([name])=>!limited||['subject','final_rate','delivery'].includes(name));
   if(fields.length)changes.client_fields=Object.fromEntries(fields.map(([name,value])=>[name,value.trim()||null]));
   if(state.vatDrafts.has(key))changes.vat_condition=state.vatDrafts.get(key);
   if(!limited){if(state.classificationDrafts.has(key))changes.classification=state.classificationDrafts.get(key);if(state.commentDrafts.has(key))changes.client_comment=state.commentDrafts.get(key);if(state.reviewDrafts.has(key))changes.review=state.reviewDrafts.get(key);if(state.sourceRateDrafts.has(key))changes.source_rate=state.sourceRateDrafts.get(key).trim()||null;if(state.markupDrafts.has(key)){const markup=state.markupDrafts.get(key).trim();if(!markup){error.textContent='Укажите наценку числом.';error.hidden=false;return;}changes.markup=markup;}if(state.companyDrafts.has(key)){const draft=state.companyDrafts.get(key);changes.company={name:(draft.name??item.company??'').trim(),inn:(draft.inn??item.inn??'').trim()||null};}if(state.companyVatDrafts.has(key))changes.company_vat=state.companyVatDrafts.get(key);if(state.typeDrafts.has(key))changes.offer_type=state.typeDrafts.get(key);if(state.invoiceDrafts.has(key))changes.invoice=Object.fromEntries(Object.entries(state.invoiceDrafts.get(key)).map(([name,value])=>[name,value.trim()||null]));}
   if(!Object.keys(changes).length){status.textContent='Нет несохранённых изменений';return;}const bank=changes.client_fields||{};if(bank.bik!==undefined&&bank.bik!==null&&!/^[0-9]{9}$/.test(bank.bik)||bank.account!==undefined&&bank.account!==null&&!/^[0-9]{20}$/.test(bank.account)){error.textContent='БИК должен содержать 9 цифр, расчётный счёт — 20 цифр. Оставьте поле пустым, если значение неизвестно.';error.hidden=false;return;}const obsolete=(changes.classification?.groups_changed?changes.classification.groups:[]).filter(g=>!state.groups.includes(g));if(obsolete.length){error.textContent='Снимите устаревшие метки, отсутствующие в текущем справочнике: '+obsolete.join(', ')+'.';error.hidden=false;return;}
   state.cardSaving.add(key);save.disabled=true;status.textContent='Сохраняем…';error.hidden=true;const snapshots=[state.clientFieldsDrafts,state.vatDrafts,state.classificationDrafts,state.classificationConfirms,state.commentDrafts,state.reviewDrafts,state.invoiceDrafts,state.typeDrafts,state.companyDrafts,state.companyVatDrafts,state.markupDrafts,state.sourceRateDrafts].map(map=>[map,JSON.stringify(map.get(key))]);const disabled=[...document.querySelectorAll('[data-card-edit]')].filter(el=>el.dataset.cardEdit===id).flatMap(el=>[...el.querySelectorAll('[data-card-save], [data-client-field], [data-company-field], [data-company-vat], [data-source-rate], [data-markup], [data-invoice-field], [data-offer-type], [data-vat-select], [data-group], [data-classification-color], [data-color-confirm], [data-classification-confirm], [data-comment-text], [data-review], [data-review-clear]')]).map(c=>[c,c.disabled]);disabled.forEach(([c])=>c.disabled=true);
   try{await post(`/api/terms/${encodeURIComponent(id)}/card`,{date:item.date,version:item.version,public_revision:item.public_text?.revision??null,comment_revision:item.client_comment?.revision??null,review_revision:item.operator_review?.revision??null,changes});if(!sameSession())return;snapshots.forEach(([map,value])=>{if(JSON.stringify(map.get(key))===value)map.delete(key);});persistCardDrafts();state.cardSaved.add(key);state.cardCompare.delete(key);if(!currentView())return;const refreshing=refreshCards();generation=state.searchRequest;const refreshed=await refreshing;if(!sameSession()||!currentView())return;state.cardSaving.delete(key);if(refreshed){if(!$('search-view').hidden)renderSearch();if(!postgres&&!$('queue').hidden)renderQueue();savedNotice('Изменения карточки сохранены. Проверьте текст для клиента.');}else notice('Изменения карточки сохранены, но обновить список не удалось. Обновите список перед продолжением.',true);}
   catch(e){if(!sameSession())return;state.cardSaving.delete(key);if(e.status===409||e.unknownWrite){state.cardConflicts.add(key);status.textContent=e.unknownWrite?'Результат сохранения неизвестен. Обновите данные и сверьте изменения.':'Данные изменились. Ваш ввод сохранён; обновите данные и сверьте изменения.';const summary=editor.closest?.('.task-main')?.querySelector('[data-summary-status]');if(summary)summary.textContent=e.unknownWrite?'Результат сохранения неизвестен':'Данные изменились; сверьте ваш ввод';}error.textContent=e.message+(e.status===409?' Данные изменились. Ваш ввод сохранён; обновите данные и сверьте их перед повторным сохранением.':' Ваш ввод сохранён в форме.');error.hidden=false;state.cardErrors.set(key,error.textContent);if(!editor.isConnected&&currentView()){notice(error.textContent,true);if(!$('search-view').hidden)renderSearch();if(!postgres&&!$('queue').hidden)renderQueue();}if(e.status===409||e.unknownWrite)editor.querySelector('[data-card-refresh]').hidden=false;save.disabled=e.status===409||e.unknownWrite;}
   finally{if(sameSession()){state.cardSaving.delete(key);disabled.forEach(([c,was])=>{if(c.isConnected&&!c.dataset.refreshFailed)c.disabled=state.cardConflicts.has(key)&&c.matches('[data-card-save]')?true:was;});if(editor.isConnected&&!state.cardConflicts.has(key)&&!save.dataset.refreshFailed)save.disabled=!item.version||!cardHasDraft(key);}}
  };
 });
}
function cardPreviewSignal(text, signal, generatedSignal){
 const expected={зелёный:'🟢 зелёный',жёлтый:'🟡 жёлтый',красный:'🔴 красный','не указан':'не указан'}[signal];
 const lines=String(text).split('\n'), commentStart=lines.findIndex(line=>/^\s*Комментарий:/.test(line)), signalLines=lines.filter((line,i)=>(commentStart<0||i<commentStart)&&line.replace(/\r$/, '').startsWith('Светофор:'));
 const exact=expected&&signalLines.length===1&&signalLines[0].replace(/\r$/, '')==='Светофор: '+expected;
 // Hide only an exact duplicate in the card; the saved client text stays unchanged.
 const hide=Boolean(exact);
 return {text:hide?lines.filter((line,i)=>!((commentStart<0||i<commentStart)&&line===signalLines[0])).join('\n'):text, mismatch:signalLines.length>0&&!exact};
}
function cardPreviewHeader(text, company, inn){
 const lines=String(text).split('\n'), header=`${company} — ИНН ${inn||'не указан'}`;
 return lines[0].replace(/\r$/, '')===header?lines.slice(1).join('\n'):text;
}
function cardPreviewDeduplicate(text, rate, rateUnit, delivery, vat, condition){
 const lines=String(text).split('\n');
 const normalize=s=>String(s??'').trim().toLowerCase().replace(/ё/g,'е').replace(/\s+/g,' ').replace(/[–—]/g,'-').replace(/\s*-\s*/g,'-');
 const normVat=s=>normalize(s).replace(/^ндс\s*/, '');
 const offer=condition?.status==='conflict'?null:condition?.value;
 const knownVat=v=>v&& !['не указан','не установлено','есть расхождение'].includes(normalize(v));
 const possibleVat=[offer,vat].filter(knownVat).map(normVat);
 const compatibleVat=condition?.status!=='conflict'&&normalize(vat)!=='есть расхождение'&&possibleVat.length&&new Set(possibleVat).size===1?possibleVat[0]:null;
 const normalizeRate=s=>normalize(s).replace(/,/g,'.').replace(/\s/g,'');
 const targetRate=rate==null||rate===''?null:normalizeRate(String(rate)+(rateUnit==='percent'?'%':rateUnit||''));
 const count=prefix=>lines.filter(line=>line.startsWith(prefix)).length;
 let inComment=false;
 return lines.filter(line=>{
  if(/^\s*Комментарий:/.test(line))inComment=true;
  if(inComment)return true;
  if(line.startsWith('НДС: ')&&count('НДС: ')===1&&compatibleVat&&normVat(line.slice(5))===compatibleVat)return false;
  if(line.startsWith('Цена: ')&&count('Цена: ')===1&&targetRate&&normalizeRate(line.slice(6))===targetRate)return false;
  if(line.startsWith('Выдача: ')&&count('Выдача: ')===1&&delivery!=null&&normalize(line.slice(8))===normalize(delivery))return false;
  return true;
 }).join('\n');
}
function cardPreviewComment(text, comment){
 if(!comment)return {duplicate:false,mismatch:false};
 // Match Python's splitlines(), including its treatment of the final line break.
 const lines=value=>{const parts=String(value).split(/\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]/);if(parts.at(-1)==='')parts.pop();return parts;};
 const actual=lines(text), expected=lines('Комментарий: '+comment);
 const start=actual.findIndex(line=>line.trim().startsWith('Комментарий:'));
 if(start<0)return {duplicate:false,mismatch:false};
 const tail=actual.slice(start), duplicate=tail.length===expected.length&&tail.every((line,i)=>line===expected[i]);
 return {duplicate,mismatch:!duplicate};
}
function cardPublicTextControl(card,editable){
 if(!editable){
  const preview=card.public_text?.preview||card.public_text?.text;
  return preview?`<textarea class="preview-text" readonly aria-label="Текст для клиента">${esc(preview)}</textarea>`:'';
 }
 return `<p><button type="button" class="secondary" data-public-text="${esc(card.term_id)}">Текст для клиента</button> ${card.public_text?.stale?'<span class="reasons">Текст устарел — проверьте и сохраните заново</span>':card.public_text?.revision?'Сохранён':'Заготовка'}${(card.public_text?.warnings||[]).some(w=>w.includes('строки НДС'))?' <span class="reasons">Проверьте строки НДС</span>':''}</p>`;
}
function taskCard(t, searchable=false){const status=normalized(t.status);const terms=t.terms||{};const val=(...keys)=>{for(const k of keys){if(terms[k]!==undefined&&terms[k]!==null&&terms[k]!=='')return terms[k];if(t[k]!==undefined&&t[k]!==null&&t[k]!=='')return t[k];}return null;}; const rateUnit=val('rate_unit')==='percent'?'%':(val('rate_unit')||'');const finalRate=t.final_rate??null;const rawSignal=val('traffic_light','signal','color');const signal=({green:'зелёный',yellow:'жёлтый',red:'красный',зеленый:'зелёный',зелёная:'зелёный',зеленая:'зелёный',желтый:'жёлтый',жёлтая:'жёлтый',желтая:'жёлтый',красная:'красный'})[rawSignal]||display(rawSignal);const vat=t.company_vat&&typeof t.company_vat==='object'?(t.company_vat.conflict?'есть расхождение':t.company_vat.value||'не указан'):display(t.company_vat);const reasons=Array.isArray(t.reasons)?t.reasons:[t.reasons].filter(Boolean);
 const readOnly=searchable&&state.offerSearch, editorEnabled=readOnly&&state.offerEdit, fullEdit=editorEnabled&&state.offerFullEdit;
 const card=searchable?t:state.queueCards.get(String(t.term_id));const clientSubject=card?clientFieldValue(card,'subject',val('purpose','purposes','assignment','category')??t.invoice?.subject):val('purpose','purposes','assignment','category')??t.invoice?.subject,clientRate=card?clientFieldValue(card,'final_rate',card.final_rate??null):finalRate,clientDelivery=card?clientFieldValue(card,'delivery',val('delivery','delivery_time','duration_text','duration','term')):val('delivery','delivery_time','duration_text','duration','term');const invoice=t.invoice||{};const preview=cardPreviewSignal(card?.public_text?.preview??card?.public_text?.text??'',signal,card?.public_text?.generated_signal);const commentPreview=cardPreviewComment(card?.public_text?.preview??card?.public_text?.text??'',card?.client_comment?.text);const previewText=cardPreviewDeduplicate(cardPreviewHeader(preview.text,t.company,t.inn),clientRate,Object.prototype.hasOwnProperty.call(card?.client_fields||{},'final_rate')?'%':rateUnit,clientDelivery,vat,card?.vat_condition||t.vat_condition);
 const editors=!card?'':fullEdit||!readOnly?
  reviewEditor(card)+offerTypeEditor(card)+companyEditor(card)+invoiceEditor(card)+clientFieldsEditor(card)+markupEditor(card)+vatEditor(card,searchable?'search':'queue')+classificationEditor(card,searchable?'search':'queue'):
  editorEnabled?clientFieldsEditor(card,true)+vatEditor(card,'search'):'';
 return `<article class="task-card"><div class="task-top">${readOnly&&!(searchable&&state.offerCommonPreview)?'':searchable?`<input type="checkbox" aria-label="Выбрать ${esc(t.company)}" data-source-select="${esc(t.term_id)}" ${state.searchSelected.has(String(t.term_id))?'checked':''}>`:status==='pending'&&(!state.chatMode||state.offerPrepare)?`<input type="checkbox" aria-label="Выбрать ${esc(t.company)}" data-select="${esc(t.id)}" ${state.selected.has(String(t.id))?'checked':''}>`:''}<div class="task-main">${card&&(!readOnly||editorEnabled)?`<div data-card-edit="${esc(card.term_id)}">`: ''}<details class="card-disclosure" data-card-details="${esc((searchable?'search:':'queue:')+t.date+':'+t.term_id)}" ${state.expandedCards.has((searchable?'search:':'queue:')+t.date+':'+t.term_id)?'open':''}><summary class="card-summary"><div class="task-title"><h3>${esc(t.company)} <span class="inn">ИНН ${esc(display(t.inn))}</span></h3><span class="pill ${esc(status)}">${esc(searchable?innStatusText(t):status==='removed'&&t.withdrawal?.action==='replace'?'Заменено':labels[status]||verificationLabels[t.inn_status]||'Статус проверки не указан')}</span></div><div class="card-brief"><span><b>Источник:</b> ${esc(display(t.source_chat))} · ${esc(platformLabel(t.source_platform))}</span><span><b>Светофор:</b> <strong class="${signal==='зелёный'?'green':signal==='жёлтый'?'yellow':signal==='красный'?'red':''}">${({зелёный:'🟢',жёлтый:'🟡',красный:'🔴'})[signal]||'⚪'} ${esc(signal)}</strong></span></div><div class="card-conditions">${!(card?.public_text?.preview||card?.public_text?.text)?`<span><b>Назначение:</b> ${esc(display(clientSubject))}</span>`:''}<span><b>Цена для передачи:</b> ${clientRate!==null&&clientRate!==undefined&&clientRate!==''?esc(display(clientRate))+(Object.prototype.hasOwnProperty.call(card?.client_fields||{},'final_rate')?'%':esc(rateUnit)):'не согласована'}</span><span><b>${Object.prototype.hasOwnProperty.call(card?.client_fields||{},'final_rate')?'Прежняя наценка':'Наценка'}:</b> ${esc((card?card.markup:t.markup)==null?'не согласована':`${card?card.markup:t.markup} п.п.`)}</span><span><b>НДС предложения:</b> ${esc((card?.vat_condition||t.vat_condition)?.status==='conflict'?'есть расхождение':(card?.vat_condition||t.vat_condition)?.value||'не указан')}</span>${vat!=='не указан'?`<span><b>НДС компании:</b> ${esc(vat)}</span>`:''}<span><b>Выдача:</b> ${esc(display(clientDelivery))}</span></div>${offerType(t)==='invoice'?`<p class="helper"><b>Счёт:</b> № ${esc(display(invoice.number,'не указан'))} · ${esc(display(invoice.subject,'предмет не указан'))} · сумма ${esc(invoice.amount===null||invoice.amount===undefined||invoice.amount===''?'не указана':String(invoice.amount)+(invoice.currency?' '+invoice.currency:' (валюта не указана)'))}</p>`:''}${card?.public_text?.preview||card?.public_text?.text?`<div class="card-client">${card.public_text.stale?'<b>Текст устарел — проверьте перед копированием:</b> ':card.public_text.revision?'':'<b>Заготовка текста — проверьте:</b> '}<span>${esc(previewText)}</span>${preview.mismatch?'<p class="reasons">Светофор в тексте отличается от светофора карточки — проверьте.</p>':''}</div>`:'<p class="helper">Текст для клиента не указан.</p>'}${card?.client_comment?.text&&!commentPreview.duplicate?`<p class="helper" style="white-space:pre-wrap"><b>Комментарий:</b> ${esc(card.client_comment.text)}</p>${commentPreview.mismatch?'<p class="reasons">Комментарий в тексте отличается от сохранённого комментария — проверьте.</p>':''}`:''}${(card?.documents||[]).some(d=>d.share_selected)?`<p class="helper">Файлы для отправки: ${esc((card.documents||[]).filter(d=>d.share_selected).map(d=>(d.name||d.filename||'Документ')+(d.share_url?'': ' (ссылка пока недоступна)')).join('; '))}.</p>`:''}${reasons.length?`<div class="reasons"><strong>Причина:</strong> ${esc(reasons.map(r=>reasonLabels[r]||display(r)).join('; '))}</div>`:''}<p class="helper" data-summary-status role="status">${card&&state.cardConflicts.has(card.date+':'+card.term_id)?'Данные изменились; сверьте ваш ввод':card&&cardHasDraft(card.date+':'+card.term_id)?'Есть несохранённые изменения':card&&state.cardSaved.has(card.date+':'+card.term_id)?'Сохранено':''}</p><span class="card-summary-action">${readOnly&&!editorEnabled?'Условия и файлы':'Редактирование и файлы'}</span></summary>${card?`<div class="card-bank" data-bank-brief>${bankBrief(...(readOnly&&!fullEdit?[card.client_fields?.bik,card.client_fields?.account]:bankDraftValues(card)))}</div>`:''}<p class="offer-type">${esc(typeLabel(t))}</p>${!searchable&&t.inn_status==='unverified'&&t.inn?`<p class="helper">${esc(innStatusText(t))}</p>`:''}${invoiceSummary(t)}${card?readOnly?offerFiles(card,true)+cardPublicTextControl(card,state.offerPublicText)+editors:offerFiles(card)+cardPublicTextControl(card,true)+editors:'<p class="helper">Редактирование недоступно: актуальная карточка предложения не найдена.</p>'}<div class="facts"><div class="fact"><span>НДС компании</span><strong>${esc(vat)}</strong></div>${!card?`<div class="fact"><span>Назначение</span><strong>${esc(display(clientSubject))}</strong></div><div class="fact"><span>${Object.prototype.hasOwnProperty.call(card?.client_fields||{},'final_rate')?'Цена для передачи (указана пользователем)':'Цена для передачи'}</span><strong>${esc(clientRate===null?'на согласовании':`${clientRate}${Object.prototype.hasOwnProperty.call(card?.client_fields||{},'final_rate')?'%':rateUnit}`)}</strong></div><div class="fact"><span>Выдача</span><strong>${esc(display(clientDelivery))}</strong></div><div class="fact"><span>Светофор</span><strong class="${signal==='зелёный'?'green':signal==='жёлтый'?'yellow':signal==='красный'?'red':''}">${esc(signal)}</strong></div>`:''}</div>${t.withdrawal?`<p class="reasons"><strong>${t.withdrawal.action==='replace'?'Заменено':'Снято'}:</strong> ${esc(t.withdrawal.reason||'причина не указана')} · ${esc(t.withdrawal.at||'дата не указана')}${t.withdrawal.new_term_id?` · новая версия № ${esc(t.withdrawal.new_term_id)}`:''}</p>`:''}${t.comparison?`<p class="helper"><strong>Сравнение источников:</strong> ${esc(t.comparison.lowest?'Наименьшая исходная ставка при сопоставимых условиях. ': '')}${esc(t.comparison.note)} · источник: ${esc(display(t.source_chat))}</p>`:''}${reasons.length?`<div class="reasons"><strong>Причина:</strong> ${esc(reasons.map(r=>reasonLabels[r]||display(r)).join('; '))}</div>`:''}<details class="task-details"><summary>Источник, условия и документы</summary><div class="detail-grid"><p><b>Подтверждение идентичности / ИНН:</b> ${esc(confirmationText(t.identity_confirmation))}</p><p><b>Чат-источник:</b> ${esc(display(t.source_chat))} · ${esc(platformLabel(t.source_platform))}</p><p><b>Дата предложения:</b> ${esc(display(t.date))}${t.source_time?` · время исходного сообщения: ${esc(t.source_time)}`:''}</p><p><b>Исходная ставка:</b> ${esc(val('rate_text')|| (val('rate')!==null?`${val('rate')}${rateUnit}`:display(val('source_rate','original_rate'))))}</p><p><b>${Object.prototype.hasOwnProperty.call(card?.client_fields||{},'final_rate')?'Прежняя наценка:':'Наценка:'}</b> ${esc(val('markup')===null?'не согласована':`${val('markup')} п.п.`)}</p><p><b>Условия:</b> ${esc(display(val('conditions','notes')))}</p><p><b>Ограничения:</b> ${esc(display(val('restrictions')))}</p><p><b>НДС варианта / оплата:</b> ${esc(display(val('vat')))} / ${esc(display(val('payment')))}</p><p><b>Тип / основание ставки:</b> ${esc(display(val('rate_type')))} / ${esc(display(val('rate_basis')))}</p><p><b>Светофор, основание:</b> ${esc(display(val('traffic_light_source','signal_source','color_source')))} · ${esc(display(val('color_date'),'дата не указана'))}</p><p><b>НДС компании, происхождение:</b> ${esc(t.company_vat?.records?.map(x=>`${x.value}, ${x.source}, ${x.date}, ${x.status}`).join('; ')||'не указано')}</p><p><b>Документы предложения:</b> ${esc(taskDocs(t.documents))}</p>${offerType(t)==='invoice'?`<p><b>Срок действия счёта:</b> ${esc(display(invoice.due_date))}</p><p><b>НДС счёта:</b> ${esc(display(invoice.vat))}</p><p><b>Описание счёта:</b> ${esc(display(invoice.description))}</p><p><b>Происхождение сведений по записи оператора:</b> ${esc(display(invoice.field_provenance,'не указано'))}</p><p><b>Расхождения:</b> ${esc(display(invoice.discrepancies,'не указаны'))}</p><p><b>ID счёта в реестре:</b> ${esc(display(invoice.id))}</p>`:''}</div>${t.message_id?`<p><button class="link-button" data-message="${esc(t.message_id)}">Открыть исходное сообщение</button></p>`:''}</details>${card&&(!readOnly||editorEnabled)?(readOnly&&!fullEdit?'':commentEditor(card))+cardSaveEditor(card,readOnly&&!state.offerLifecycle):''}</details>${card&&(!readOnly||editorEnabled)?'</div>':''}</div></div></article>`;
}
function renderQueue(){const canPrepare=!state.chatMode||state.offerPrepare;const counts={pending:0,review:0,excluded:0,removed:0,sent:0};state.tasks.forEach(t=>{const s=normalized(t.status);if(s in counts)counts[s]++;});const items=state.tasks.filter(t=>normalized(t.status)===state.tab && matchesType(t,state.type));const tabNames={pending:'Доступные',review:'На проверке',excluded:'Исключённые',removed:'Снятые',sent:'Отправленные'};const coverage=typeof state.coverage==='string'?state.coverage:'Проверка ограничена загруженной историей; полнота истории чатов не подтверждена.';
 $('queue').innerHTML=`<button class="back" id="back">← Все чаты</button><div class="queue-head"><div><div class="eyebrow">Очередь получателя · ${esc($('date').value)}</div><h2>${esc(state.chat.name)}</h2><p class="helper">${esc(platformLabel(state.chat.platform))}</p>${!state.chat.recipient?'<p class="reasons">Роль получателя не назначена. Незавершённые задачи недоступны для подготовки.</p>':''}<p class="muted">${esc(coverage)}</p><p class="helper">Обновлено: ${esc(state.loadedAt)}</p></div><button class="secondary" id="refresh-tasks">Обновить очередь</button></div><div class="type-filter"><label for="queue-type">Тип предложения</label><select id="queue-type"><option value="all" ${state.type==='all'?'selected':''}>Все</option><option value="company" ${state.type==='company'?'selected':''}>Компании</option><option value="invoice" ${state.type==='invoice'?'selected':''}>Оплата счёта</option></select></div><div class="queue-toolbar"><div class="tabs" role="tablist" aria-label="Статус задач">${Object.keys(tabNames).map(k=>`<button role="tab" aria-selected="${state.tab===k}" class="${state.tab===k?'active':''}" data-tab="${k}">${tabNames[k]} · ${counts[k]}</button>`).join('')}</div>${canPrepare?`<button id="prepare" class="primary" ${state.selected.size?'':'disabled'}>Предпросмотр · ${state.selected.size}</button>`:''}</div><p class="helper">Счётчики статусов показывают все типы предложений.</p><div class="selection">${canPrepare&&state.tab==='pending'?'Выберите позиции для общего текста. Копирование не означает отправку.':'Причины и история доступны в карточках.'}</div><div class="task-list" style="margin-top:14px">${items.length?items.map(t=>taskCard(t,false)).join(''):state.type!=='all'?'<div class="empty"><strong>Нет записей выбранного типа</strong>Выберите другой тип или статус.</div>':`<div class="empty"><strong>${state.tab==='pending'?(counts.sent?'Нет доступных позиций':'Нет готовых позиций'): 'Здесь пока пусто'}</strong>${state.tab==='pending'?(counts.review?'Проверьте раздел «На проверке».':'За выбранный день подходящих задач нет или они уже отправлены.'):'Для этой категории нет задач на выбранную дату.'}</div>`}</div>`;
 $('queue-type').onchange=e=>{state.type=e.target.value;state.selected.clear();renderQueue();$('queue-type').focus();};$('back').onclick=loadChats;$('refresh-tasks').onclick=()=>loadTasks(true);if(canPrepare)$('prepare').onclick=prepare;bindMessages($('queue'));bindCardEditors($('queue'),[...state.queueCards.values()]);$('queue').querySelectorAll('[data-tab]').forEach(b=>b.onclick=()=>{state.tab=b.dataset.tab;renderQueue();});$('queue').querySelectorAll('[data-select]').forEach(c=>c.onchange=()=>{c.checked?state.selected.add(c.dataset.select):state.selected.delete(c.dataset.select);renderQueue();});}
function modal(title, body, footer, heading){$('modal-root').innerHTML=`<div class="modal-backdrop"><section class="modal" role="dialog" aria-modal="true" aria-labelledby="modal-title"><div class="modal-header"><div><div class="eyebrow">${esc(heading||state.chat?.name||'Передача')}</div><h2 id="modal-title">${esc(title)}</h2></div><button class="close" aria-label="Закрыть">×</button></div><div class="modal-body">${body}</div><div class="modal-footer">${footer}</div></section></div>`;const close=()=>{$('modal-root').innerHTML='';$('prepare')?.focus();};$('modal-root').querySelector('.close').onclick=close;$('modal-root').querySelector('.modal-backdrop').onclick=e=>{if(e.target.classList.contains('modal-backdrop'))close();};$('modal-root').querySelector('.close').focus();return close;}
async function showWithdrawn(){
 const postgres=state.chatMode, trigger=$('withdrawn-offers');
 const modalRoot=$('modal-root'), csrf=state.csrf, generation=state.searchRequest, date=$('date').value;
 const sameSession=()=>!postgres||state.csrf===csrf;
 const current=()=>sameSession()&&(!postgres||(generation===state.searchRequest&&date===$('date').value&&!$('search-view').hidden));
 if(postgres&&(!state.offerLifecycle||trigger.disabled||modalRoot.querySelector('.modal')))return;
 if(postgres)trigger.disabled=true;
 let entries;
 try{entries=(await api(`/api/withdrawn?date=${encodeURIComponent(date)}`)).items||[];}
 catch(e){if(current())notice(e.message,true);return;}
 finally{if(postgres&&sameSession())trigger.disabled=false;}
 if(!current()||(postgres&&modalRoot.querySelector('.modal')))return;
 const body=entries.length?`<div class="withdrawn-list">${entries.map(x=>`<div class="withdrawn-row"><div><strong>${esc(x.company)}</strong> <span class="helper">ИНН ${esc(display(x.inn))}</span><div class="helper">${esc(display(x.source_chat))} · ${esc(x.date)}</div></div>${x.reopenable?`<button type="button" class="secondary" data-reopen="${esc(x.term_id)}">Восстановить</button>`:'<span class="helper">Восстановление недоступно: заменено</span>'}</div>`).join('')}</div><p id="withdrawn-status" class="reasons" role="alert" hidden></p>`:'<div class="empty">За выбранную дату снятых предложений нет.</div>';
 const close=modal('Снятые предложения',body,`<button type="button" class="secondary" id="withdrawn-close">Закрыть</button>`,'Предложения');$('withdrawn-close').onclick=close;
 const node=modalRoot.querySelector('.modal');
 const alive=()=>current()&&modalRoot.querySelector('.modal')===node;
 node.querySelectorAll('[data-reopen]').forEach(button=>button.onclick=async()=>{
  if(postgres&&(!alive()||button.disabled))return;
  const item=entries.find(entry=>String(entry.term_id)===button.dataset.reopen);
  if(!item)return;
  button.disabled=true;
  try{
   await postOfferLifecycle(item.term_id,{
    date,version:item.version,action:'reopen',reason:'Восстановлено пользователем в кабинете',
    public_revision:null,comment_revision:null,review_revision:null,
   });
   if(postgres&&!alive())return;
   close();
   const refreshing=loadSources(), reload=state.sourceRequest;
   await refreshing;
   if(sameSession()&&(!postgres||(reload===state.sourceRequest&&!$('search-view').hidden)))savedNotice('Предложение восстановлено.');
  }catch(e){
   if(postgres&&!alive())return;
   const needsRefresh=postgres&&(e.status===409||e.unknownWrite), status=$('withdrawn-status');
   if(status){status.hidden=false;status.textContent=e.message+(needsRefresh?' Закройте и обновите список снятых.':'');}
   button.disabled=Boolean(needsRefresh);
  }
 });
}
async function createOffer(){
 const postgres=state.chatMode, trigger=$('create-offer'), attachments=!postgres||state.offerFileUpload;
 const modalOpen=()=>$('modal-root').querySelector('.modal')!==null;
 if(postgres&&(!state.offerCreate||trigger.disabled||state.createPending||modalOpen()))return;
 const date=$('date').value, csrf=state.csrf, generation=state.searchRequest;
 const sameSession=()=>!postgres||state.csrf===csrf;
 const current=()=>sameSession()&&(!postgres||(generation===state.searchRequest&&!$('search-view').hidden));
 if(postgres)trigger.disabled=true;
 let chats;
 try{chats=((await api(postgres?'/api/chat-directory':`/api/chats?date=${encodeURIComponent(date)}`)).chats||[]).filter(c=>!c.hidden);}
 catch(e){if(current()&&(!postgres||!modalOpen()))notice('Не удалось загрузить чаты: '+e.message,true);return;}
 finally{if(postgres&&sameSession())trigger.disabled=false;}
 if(!current()||(postgres&&(state.createPending||modalOpen())))return;
 const field=(id,label,type='text',extra='')=>`<label>${label}<input id="new-${id}" type="${type}" ${extra}></label>`;
 const body=`<form id="new-offer-form"><div class="new-offer-grid"><label>Чат-источник<select id="new-source" required><option value="">Выберите источник</option>${chats.map(c=>`<option value="${esc(c.id)}">${esc(c.name)} · ${esc(platformLabel(c.platform))}</option>`).join('')}</select></label><label>Тип предложения<select id="new-type" required><option value="">Выберите тип</option><option value="company">Компания</option><option value="invoice">Оплата счёта</option></select></label>${field('date','Дата предложения','date','required')}${field('company','Название компании','text','required maxlength="500"')}<div><button type="button" class="secondary" id="new-find-company">Найти компанию</button><label>Компания из справочника<select id="new-existing-company"><option value="">Новая компания</option></select></label></div>${field('inn','ИНН','text','inputmode="numeric"')}${field('subject','Назначение','text','maxlength="1000"')}${field('source-rate','Исходная ставка, %','text','inputmode="decimal"')}${field('markup','Наценка, п.п.','text','inputmode="decimal"')}${field('rate','Цена для передачи, %','text','inputmode="decimal"')}<label>Выдача<select id="new-delivery"><option value="">Не указана</option>${deliveryOptions.map(v=>`<option value="${esc(v)}">${esc(v)}</option>`).join('')}</select></label>${field('bik','БИК','text','inputmode="numeric"')}${field('account','Р/С','text','inputmode="numeric"')}<label>НДС компании<select id="new-company-vat"><option value="">Не менять / не указан</option>${state.vatOptions.map(v=>`<option value="${esc(v)}">${esc(v)}</option>`).join('')}</select><span class="helper">Изменение относится ко всем предложениям компании.</span></label><label>НДС предложения<select id="new-vat">${state.vatOptions.map(v=>`<option value="${esc(v)}" ${v==='не указан'?'selected':''}>${esc(v)}</option>`).join('')}</select></label><label>Светофор<select id="new-color"><option value="">⚪ Не указан</option><option value="green">🟢 Зелёный</option><option value="yellow">🟡 Жёлтый</option><option value="red">🔴 Красный</option></select></label></div><fieldset class="new-groups"><legend>Товарные группы</legend><div class="classification-groups">${state.groups.map(g=>`<label><input type="checkbox" data-new-group value="${esc(g)}"> ${esc(g)}</label>`).join('')}</div></fieldset><div id="new-invoice" hidden><h3>Данные счёта</h3><div class="new-offer-grid">${field('invoice-number','Номер счёта')}${field('invoice-date','Дата счёта','date')}${field('invoice-amount','Сумма','text','inputmode="decimal"')}${field('invoice-currency','Валюта')}${field('invoice-due','Оплатить до','date')}${field('invoice-subject','За что оплата')}${field('invoice-vat','НДС счёта')}</div><label>Описание счёта<textarea id="new-invoice-description" rows="2"></textarea></label></div><label>Исходное сообщение<textarea id="new-source-text" rows="3" placeholder="Текст из чата, если есть"></textarea></label><label>Комментарий для клиента<textarea id="new-comment" rows="2"></textarea></label>${attachments?'<label>Файлы<input id="new-files" type="file" multiple></label>':''}<p class="helper">Наценка прибавляется к исходной ставке. Цена для передачи, введённая вручную, имеет приоритет.${attachments?' До 10 файлов, каждый до 10 МиБ, вместе до 20 МиБ; они прикрепляются после создания.':''}</p><p id="new-status" class="reasons" role="alert" hidden></p></form>`;
 const close=modal('Новое предложение',body,`<button type="button" class="secondary" id="new-cancel">Отмена</button><button type="submit" form="new-offer-form" class="primary" id="new-submit">Создать</button>`,'Входящие предложения');
 $('new-date').value=date;$('new-type').onchange=()=>show('new-invoice',$('new-type').value==='invoice');
 const node=$('modal-root').querySelector('.modal'),alive=()=>sameSession()&&$('modal-root').querySelector('.modal')===node;let lastPayload='',operationId='',ambiguous=false,created=false,companies=[];
 const guardedClose=()=>{if(!canDismissCreate()){$('new-status').hidden=false;$('new-status').textContent='Дождитесь ответа или повторите запрос с теми же данными: результат предыдущей попытки неизвестен.';return;}close();};$('new-cancel').onclick=guardedClose;node.querySelector('.close').onclick=guardedClose;$('modal-root').querySelector('.modal-backdrop').onclick=e=>{if(e.target.classList.contains('modal-backdrop'))guardedClose();};
 $('new-find-company').onclick=async()=>{const q=$('new-company').value.trim()||$('new-inn').value.trim();if(!q){$('new-status').hidden=false;$('new-status').textContent='Введите название или ИНН для поиска компании.';return;}try{companies=(await api(`/api/companies?${new URLSearchParams({q})}`)).companies||[];if(!alive())return;$('new-existing-company').innerHTML='<option value="">Новая компания</option>'+companies.map(c=>`<option value="${esc(c.id)}">${esc(c.name)} · ИНН ${esc(c.inn||'не указан')}</option>`).join('');$('new-status').hidden=false;$('new-status').textContent=companies.length?'Выберите совпадающую компанию или оставьте новую.':'Совпадений не найдено.';}catch(e){if(alive()){$('new-status').hidden=false;$('new-status').textContent=e.message;}}};
 $('new-existing-company').onchange=()=>{const c=companies.find(x=>String(x.id)===$('new-existing-company').value);if(c){$('new-company').value=c.name;$('new-inn').value=c.inn||'';}};
 for(const id of ['new-company','new-inn'])$(id).oninput=()=>{$('new-existing-company').value='';};
 $('new-offer-form').onsubmit=async e=>{
  e.preventDefault();
  const button=$('new-submit');
  if(created||!alive()||(postgres&&button.disabled))return;
  const v=id=>$(id).value.trim(),nullable=id=>v(id)||null,files=attachments?[...$('new-files').files]:[];
  const status=$('new-status');
  if(files.length>10||files.some(f=>!f.size||f.size>10*1024*1024)||files.reduce((n,f)=>n+f.size,0)>20*1024*1024){status.hidden=false;status.textContent='Проверьте размер и количество файлов.';return;}
  if(nullable('new-bik')&&!/^[0-9]{9}$/.test(v('new-bik'))||nullable('new-account')&&!/^[0-9]{20}$/.test(v('new-account'))){status.hidden=false;status.textContent='БИК должен содержать 9 цифр, Р/С — 20 цифр.';return;}
  const type=v('new-type'),payload={date:v('new-date'),chat_id:Number(v('new-source')),offer_type:type,company:{id:nullable('new-existing-company')?Number(v('new-existing-company')):null,name:v('new-company'),inn:nullable('new-inn')},source_text:$('new-source-text').value,source_rate:nullable('new-source-rate'),markup:nullable('new-markup'),company_vat:nullable('new-company-vat'),fields:{subject:nullable('new-subject'),final_rate:nullable('new-rate'),delivery:nullable('new-delivery'),bik:nullable('new-bik'),account:nullable('new-account')},vat_condition:v('new-vat'),groups:[...node.querySelectorAll('[data-new-group]:checked')].map(x=>x.value),color:nullable('new-color'),comment:v('new-comment'),invoice:type==='invoice'?{number:nullable('new-invoice-number'),date:nullable('new-invoice-date'),amount:nullable('new-invoice-amount'),currency:nullable('new-invoice-currency'),due_date:nullable('new-invoice-due'),subject:nullable('new-invoice-subject'),vat:nullable('new-invoice-vat'),description:nullable('new-invoice-description')}:null};
  const serialized=JSON.stringify(payload);if(ambiguous&&serialized!==lastPayload){status.hidden=false;status.textContent='Результат предыдущей попытки неизвестен. Верните прежние данные и повторите сохранение, чтобы не создать дубль.';return;}if(serialized!==lastPayload){lastPayload=serialized;operationId=crypto.randomUUID().replace(/-/g,'');}button.disabled=true;state.createPending=true;status.hidden=false;status.textContent='Создаём предложение…';
  try{const result=await post('/api/offers/create',{...payload,operation_id:operationId});if(!sameSession())return;created=true;ambiguous=false;let fileError='';if(files.length&&current()){try{const contents=await Promise.all(files.map(async f=>({name:f.name,data:await readFileBase64(f)})));if(current())await postOfferDocumentFiles(result.term_id,{date:payload.date,version:result.item.version,files:contents});}catch(e){fileError=' Предложение создано, но загрузка файлов не подтверждена: '+e.message+' Проверьте карточку перед повторной загрузкой.';}}state.createPending=false;if(!alive())return;close();if(!current())return;$('date').value=payload.date;$('source-filter').value='';const loading=loadSources();const reload=state.sourceRequest;await loading;if(sameSession()&&(!postgres||(reload===state.sourceRequest&&!$('search-view').hidden)))notice('Предложение создано.'+fileError,Boolean(fileError));}catch(e){if(!alive())return;ambiguous=!e.status||e.status>=500;state.createPending=ambiguous;status.textContent=e.message+(ambiguous?' Результат неизвестен: повторите с теми же данными.':' Данные сохранены в форме.');button.disabled=false;}
 };
}
async function prepare(){
 notice('');const button=$('prepare'), chat=state.chat, date=$('date').value, csrf=state.csrf;
 const current=()=>!state.chatMode||(state.csrf===csrf&&queueVisible(chat)&&$('date').value===date);
 button.disabled=true;button.textContent='Проверяем…';
 try{
  const selected=state.tasks.filter(t=>state.selected.has(String(t.id)));
  const versions=Object.fromEntries(selected.map(t=>[t.id,t.version]));
  const block=await post('/api/blocks',{chat_id:chat.id,date,task_ids:selected.map(t=>t.id),versions});
  if(!current())return;
  state.block=block;renderPreview();
 }catch(e){if(current()){notice(e.message,true);await loadTasks();}}
 finally{if(current()&&$('prepare')){$('prepare').disabled=!state.selected.size;$('prepare').textContent=`Предпросмотр · ${state.selected.size}`;}}
}
const missingShareLinkWarnings = warnings => (warnings||[]).filter(w=>w.reason==='Отмеченные файлы не включены в текст: публичный адрес файлов не настроен.');
function previewWarnings(warnings){return (warnings||[]).length?`<div class="reasons"><strong>Вопросы для проверки:</strong> ${esc(warnings.map(w=>`Вариант № ${w.term_id}: ${reasonLabels[w.reason]||w.reason}`).join('; '))}</div>`:'';}
function blockDialogCurrent(block){
 const root=$('modal-root'), node=root.querySelector('.modal'), csrf=state.csrf, chat=state.chat;
 const date=$('date').value, taskRequest=state.taskRequest, searchRequest=state.searchRequest;
 const views=['chats-view','search-view','history-view','review-view'].map(id=>$(id).hidden);
 return ()=>state.csrf===csrf&&state.block===block&&state.chat===chat&&$('date').value===date
  &&state.taskRequest===taskRequest&&state.searchRequest===searchRequest
  &&['chats-view','search-view','history-view','review-view'].every((id,index)=>$(id).hidden===views[index])
  &&root.querySelector('.modal')===node;
}
function renderPreview(){const b=state.block;const canConfirm=!state.chatMode||state.offerConfirm;const stale=b.stale?'<div class="notice">Данные изменились с момента подготовки. Перепроверьте блок перед копированием.</div>':'';const warnings=previewWarnings(b.warnings);const close=modal('Текст для передачи',`${stale}${warnings}<p class="muted">Проверьте текст и скопируйте его. Подготовка и копирование не подтверждают отправку.</p><label for="preview" class="sr-only">Текст для копирования</label><textarea id="preview" class="preview-text" readonly>${esc(b.text)}</textarea><p class="helper">Если копирование не сработало, выделите текст в поле и скопируйте вручную.</p><div id="copy-status" role="status" class="helper"></div>`,`<button class="secondary" id="copy">Скопировать текст</button>${canConfirm?'<button class="primary" id="send-step">Отметить отправку</button>':''}`);
 const current=blockDialogCurrent(b);
 let busy=false;
 function setBusy(value){
  busy=value;$('copy').disabled=value;
  if(canConfirm)$('send-step').disabled=value;
 }
 $('copy').onclick=async()=>{
  if(busy||!current())return;
  setBusy(true);
  try{
   const latest=await api(`/api/blocks/${encodeURIComponent(b.id)}`);
   if(!current())return;
   if(latest.stale){
    state.block=latest;renderPreview();
    $('copy-status').textContent='Данные изменились с момента подготовки. Вернитесь к очереди и подготовьте новый блок.';
    return;
   }
   try{
    await navigator.clipboard.writeText(latest.text);
    if(current())$('copy-status').textContent='Скопировано';
   }catch(e){
    if(!current())return;
    $('preview').focus();$('preview').select();
    $('copy-status').textContent='Не удалось скопировать автоматически. Текст выделен: скопируйте его вручную.';
   }
  }catch(e){if(current())$('copy-status').textContent='Не удалось перепроверить данные. '+e.message;}
  finally{if(current())setBusy(false);}
 };
 if(canConfirm)$('send-step').onclick=async()=>{
  if(busy||!current())return;
  setBusy(true);
  try{
   const latest=await api(`/api/blocks/${encodeURIComponent(b.id)}`);
   if(!current())return;
   state.block=latest;close();renderSend();
  }catch(e){if(current())$('copy-status').textContent='Не удалось перепроверить блок. '+e.message;}
  finally{if(current())setBusy(false);}
 };
}
function renderSend(){const b=state.block;const chosen=(b.items||state.tasks).filter(t=>(b.task_ids||[]).map(String).includes(String(t.id)));const docs=b.document_candidates||b.documents||[];const snapshotIds=new Set((b.documents||[]).map(d=>String(d.id)));const close=modal('Что было отправлено?',`<p class="muted">Отметьте только фактически отправленные позиции и файлы. Физическую отправку выполняет человек.</p>${b.repeatMode?'<div class="notice">Это отдельное повторное физическое событие, а не повтор сетевого запроса.</div><div class="check-row"><input type="checkbox" id="repeat-confirm"><label for="repeat-confirm">Подтверждаю, что отправка действительно состоялась повторно</label></div>':''}${b.stale&&!b.repeatMode?'<div class="notice">Данные изменились с момента подготовки блока. Если вы уже отправили именно этот текст, можно явно зафиксировать факт.</div><div class="check-row"><input type="checkbox" id="stale-confirm"><label for="stale-confirm">Подтверждаю фактическую отправку устаревшего блока</label></div>':''}<div class="field"><strong>Позиции</strong>${chosen.map(t=>`<div class="check-row"><input type="checkbox" id="sent-${esc(t.id)}" value="${esc(t.id)}" class="sent-task" ${b.repeatMode?'':'checked'}><label for="sent-${esc(t.id)}">${esc(t.company)} · ИНН ${esc(display(t.inn))}</label></div>`).join('')}</div><div class="field"><strong>Прикреплённые файлы</strong>${docs.length?docs.map(d=>`<div class="check-row"><input type="checkbox" id="doc-${esc(d.id)}" value="${esc(d.id)}" class="sent-doc" data-exception="${!d.ready||!snapshotIds.has(String(d.id))}"><label for="doc-${esc(d.id)}">${esc(d.name||d.filename||d.id)}${!d.ready?' · не проверен или недоступен':''}${!snapshotIds.has(String(d.id))?' · отсутствовал в снимке блока':''}</label></div>`).join(''):'<p class="helper">Нет доступных файлов в блоке.</p>'}</div><div class="field" id="document-exception" hidden><div class="notice">Отмечен файл, которого не было в снимке или который сейчас не готов. Это регистрация фактической отправки и не подтверждает файл.</div><div class="check-row"><input type="checkbox" id="actual-document-confirm"><label for="actual-document-confirm">Подтверждаю, что указанный файл действительно был отправлен</label></div><label for="actual-document-reason">Основание регистрации</label><textarea id="actual-document-reason" rows="2" placeholder="Укажите, откуда известно об отправке"></textarea></div><div class="field"><label for="actual-text">Фактический текст, если известен</label><textarea id="actual-text" rows="4" placeholder="Оставьте пустым, если фактический текст неизвестен"></textarea><p class="helper">Черновик не считается доказательством содержимого отправки.</p></div><div class="field"><label for="actual-time">Фактическое время отправки, если известно</label><input id="actual-time" type="text" placeholder="Например, 17.11.2026 15:30"><p class="helper">Укажите только известное время. Время регистрации сохраняется отдельно.</p></div><div id="send-error" class="notice error" role="alert" hidden></div>`,`<button class="secondary" id="cancel-send">Назад</button><button class="primary" id="confirm-send">Записать факт отправки</button>`);
 const current=blockDialogCurrent(b);
 let sending=false;
 $('cancel-send').onclick=()=>{if(current()){close();renderPreview();}};
const updateDocumentException=()=>show('document-exception',!!document.querySelector('.sent-doc[data-exception="true"]:checked'));document.querySelectorAll('.sent-doc').forEach(input=>input.onchange=updateDocumentException);let operationId=crypto.randomUUID();$('confirm-send').onclick=async()=>{if(sending||!current())return;const task_ids=[...document.querySelectorAll('.sent-task:checked')].map(x=>Number(x.value));if(!task_ids.length&&!document.querySelector('.sent-doc:checked')){$('send-error').textContent='Выберите хотя бы одну фактически отправленную позицию или файл.';show('send-error');return;}const unusualDocument=!!document.querySelector('.sent-doc[data-exception="true"]:checked');if(unusualDocument&&(!$('actual-document-confirm').checked||!$('actual-document-reason').value.trim())){$('send-error').textContent='Подтвердите фактическую отправку такого файла и укажите основание.';show('send-error');return;}if(b.repeatMode&&!$('repeat-confirm')?.checked){$('send-error').textContent='Подтвердите, что повторная отправка действительно состоялась.';show('send-error');return;}if(b.stale&&!$('stale-confirm')?.checked&&!b.repeatMode){$('send-error').textContent='Подтвердите, что устаревший блок действительно был отправлен.';show('send-error');return;}const btn=$('confirm-send');sending=true;btn.disabled=true;try{const result=await post(`/api/blocks/${encodeURIComponent(b.id)}/send`,{task_ids,document_ids:[...document.querySelectorAll('.sent-doc:checked')].map(x=>Number(x.value)),operation_id:operationId,actual_text:$('actual-text').value||null,actual_time:$('actual-time').value.trim()||null,actual_document_confirmed:unusualDocument,actual_document_reason:unusualDocument?$('actual-document-reason').value.trim():null,repeat:!!b.repeatMode,stale_send_confirmed:!!$('stale-confirm')?.checked,version:b.version});if(!current())return;close();state.selected.clear();notice(result.warning||'Факт отправки записан. Неотмеченные позиции остаются в очереди.');if(!$('history-view').hidden)await loadHistory();else await loadTasks();}catch(e){if(!current())return;$('send-error').textContent=e.message+(e.status===409?' Обновите очередь и проверьте историю.':' Проверьте историю перед повтором.');show('send-error');}finally{if(current()){sending=false;btn.disabled=false;}}};}
function bindMessages(root){root.querySelectorAll('[data-message]').forEach(button=>button.onclick=async()=>{const csrf=state.csrf, generation=state.searchRequest, reviewRequest=state.reviewRequest, inQueue=root===$('queue'), inReview=root===$('review-results'), chat=state.chat, readOnly=state.offerSearch;
 const current=()=>!readOnly||(state.csrf===csrf&&button.isConnected&&(inReview
  ?reviewRequest===state.reviewRequest&&!$('review-view').hidden
  :generation===state.searchRequest&&(inQueue?queueVisible(chat):!$('search-view').hidden)));try{const m=await api(`/api/messages/${encodeURIComponent(button.dataset.message)}`);if(!current())return;modal('Исходное сообщение',`<p class="muted">${esc(m.chat)} · ${esc(platformLabel(m.platform))} · ${esc(m.date)} ${esc(m.time||'')}</p><textarea class="preview-text" readonly aria-label="Исходный текст">${esc(m.text)}</textarea>`,`<button class="secondary" id="close-message">Закрыть</button>`);$('close-message').onclick=()=>$('modal-root').querySelector('.close').click();}catch(e){if(current())notice(e.message,true);}});}
async function search(){const q=new URLSearchParams({q:$('search-input').value.trim(),date:$('date').value});const filters={'category':'filter-category','max_duration':'filter-duration','min_rate':'filter-min-rate','max_rate':'filter-rate','rate_type':'filter-rate-type','rate_basis':'filter-rate-basis','color':'filter-color','vat_condition':'filter-vat'};for(const [key,id] of Object.entries(filters)){const value=$(id).value.trim();if(value)q.set(key,value);}if($('filter-group').value)q.append('group',$('filter-group').value);if($('source-filter').value)q.set('source_chat_id',$('source-filter').value);const request=++state.searchRequest;state.searchControls=searchControls();state.searchResults=null;state.searchSelected.clear();state.selectionRevision++;state.searchQuery=q.toString();if((q.has('min_rate')||q.has('max_rate'))&&(!q.has('rate_type')||!q.has('rate_basis'))){$('search-results').innerHTML='<div class="empty">Укажите тип и основание ставки, чтобы показать предложения.</div>';notice('Для числового фильтра ставки укажите тип и основание ставки.',true);return;}notice('');setLoading($('search-results'),'Загружаем предложения…');try{const data=await api(`/api/search?${q}`);if(request!==state.searchRequest)return;acceptSearchResults(data);renderSearch();return true;}catch(e){if(request!==state.searchRequest)return;$('search-results').innerHTML='';notice(e.message,true);return false;}}
function renderSearch(){const data=state.searchResults;if(!data)return;const canSelect=!state.offerSearch||state.offerCommonPreview;const results=(data.results||[]).filter(t=>matchesType(t,$('search-type').value));const filterKeys=new Set(['group','category','color','duration','rate','rate_comparability','vat_condition']);const unknown=t=>Array.isArray(t.unknown)?t.unknown:[];const uncertain=results.filter(t=>unknown(t).some(x=>filterKeys.has(x)));const review=results.filter(t=>!unknown(t).some(x=>filterKeys.has(x))&&unknown(t).length);const full=results.filter(t=>!unknown(t).length);const labelsFor=items=>items.map(x=>searchUnknownLabels[x]||reasonLabels[x]||x).join('; ');const group=(title,items)=>items.length?`<div class="section-heading search-heading"><h3>${title} · ${items.length}</h3></div>${items.map(t=>{const filters=unknown(t).filter(x=>filterKeys.has(x)),reasons=unknown(t).filter(x=>!filterKeys.has(x));return `<div class="result">${filters.length?`<div class="reasons"><strong>Соответствие фильтрам не установлено:</strong> ${esc(labelsFor(filters))}</div>`:''}${reasons.length?`<div class="reasons"><strong>Требует проверки:</strong> ${esc(labelsFor(reasons))}</div>`:''}${taskCard(t,true)}</div>`;}).join('')}`:'';$('search-results').innerHTML=results.length?`<div class="queue-toolbar"><p class="helper">${esc(data.coverage_warning||'Проверка ограничена загруженной историей.')}${!canSelect?'':` Выбрано: ${state.searchSelected.size}.`}</p>${!canSelect?'':`<div><button class="secondary icon-button" id="source-select-all" type="button" aria-label="Выбрать все видимые" title="Выбрать все видимые"><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="3" width="18" height="18" rx="3"/><path d="m7 12 3 3 7-7"/></svg></button> <button class="secondary icon-button" id="source-clear" type="button" aria-label="Снять выбор" title="Снять выбор"><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="3" width="18" height="18" rx="3"/><path d="m8 8 8 8M16 8l-8 8"/></svg></button> <button class="secondary" id="source-common-preview" ${state.searchSelected.size?'':'disabled'}>Общий текст · ${state.searchSelected.size}</button> ${state.offerSearch&&!state.offerPrepare?'':`<button class="primary" id="source-to-recipient" ${state.searchSelected.size?'':'disabled'}>Выбрать получателя · ${state.searchSelected.size}</button>`}</div>`}</div>${!canSelect?'':'<div id="source-preview-error" class="notice error" role="alert" hidden></div>'}`+group('Предложения',full)+group('Предложения с вопросами на проверке',review)+group('Соответствие фильтрам не установлено',uncertain):'<div class="empty"><strong>Ничего не найдено</strong>В загруженных данных за выбранную дату совпадений нет.</div>';bindMessages($('search-results'));if(state.offerSearch){if(state.offerEdit)bindCardEditors($('search-results'),results,!state.offerFullEdit);else {bindCardDisclosure($('search-results'));if(state.offerPublicText)bindPublicText($('search-results'),results);if(state.offerFileShare||state.offerFileUpload)bindOfferFiles(results,$('search-results'));}}else bindCardEditors($('search-results'),results);if(!canSelect)return;$('source-select-all')?.addEventListener('click',()=>{results.forEach(t=>state.searchSelected.set(String(t.term_id),t));state.selectionRevision++;renderSearch();});$('source-clear')?.addEventListener('click',()=>{state.searchSelected.clear();state.selectionRevision++;renderSearch();});$('source-to-recipient')?.addEventListener('click',chooseRecipient);$('source-common-preview')?.addEventListener('click',commonPreview);$('search-results').querySelectorAll('[data-source-select]').forEach(c=>c.onchange=()=>{const id=c.dataset.sourceSelect;const item=results.find(t=>String(t.term_id)===id);if(c.checked&&item)state.searchSelected.set(id,item);else state.searchSelected.delete(id);state.selectionRevision++;renderSearch();});}

function publicTextEditor(item){
 const postgres=state.offerSearch, csrf=state.csrf;
 if(!item||(postgres&&(!state.offerPublicText||$('modal-root').querySelector('.modal'))))return;
 const date=$('date').value, inSearch=!$('search-view').hidden, query=inSearch?state.searchQuery:new URLSearchParams({date}).toString(), controls=state.searchControls, chat=state.chat;
 let request=state.searchRequest;
 const sameSession=()=>!postgres||state.csrf===csrf;
 const current=()=>sameSession()&&date===$('date').value&&(inSearch?query===state.searchQuery&&controls===searchControls()&&request===state.searchRequest&&!$('search-view').hidden:queueVisible(chat));
 if(!current()){notice('Параметры поиска изменились. Обновите поиск и откройте текст заново.',true);return;}
 let latest=item;
 const commentDetail=t=>t.client_comment?.text?`<p class="helper" style="white-space:pre-wrap"><strong>Комментарий:</strong> ${esc(t.client_comment.text)}<br>Он добавляется к тексту при сборке и редактируется в карточке предложения.</p>`:'';
 const detail=t=>`<p><b>Дата:</b> ${esc(t.date)} · <b>Источник:</b> ${esc(display(t.source_chat))}</p><p><b>Условия и внутренние замечания:</b> ${esc(display(t.terms,'не указаны'))}</p><p><b>Данные счёта:</b> ${esc(display(t.invoice,'не указаны'))}</p><p><b>Вопросы:</b> ${esc(display([...(t.unknown||[]),...(t.public_text?.warnings||[])].map(x=>searchUnknownLabels[x]||reasonLabels[x]||x),'нет'))}</p><p><b>Сохранённый текст на сервере:</b></p><pre class="public-current">${esc(t.public_text?.text||'')}</pre><p><b>Предпросмотр сохранённого текста при сборке:</b> несохранённые правки и отдельный комментарий здесь не отображаются.</p><pre class="public-current">${esc(t.public_text?.preview??t.public_text?.text??'')}</pre>`;
 const close=modal('Текст для клиента · '+item.company,`<p class="muted">Текст сохраняется для этого варианта и используется в общем тексте. Проверьте полное назначение, срок и дату, существенные условия и счёт. Сохранение не подтверждает счёт или отправку.</p><div id="public-stale" class="notice error" ${item.public_text?.stale?'':'hidden'}>Данные изменились после сохранения текста. Сверьте условия ниже и явно сохраните исправленный текст заново.</div><details open><summary>Условия и внутренние замечания</summary><div id="public-details">${detail(item)}</div>${item.message_id?'<button type="button" class="link-button" id="public-original">Показать исходное сообщение</button><pre id="public-original-text" class="public-current" hidden></pre>':''}</details><label for="public-text">Текст для клиента</label><textarea id="public-text" class="preview-text">${esc(item.public_text?.text||'')}</textarea><div id="public-comment">${commentDetail(item)}</div><div id="public-status" class="helper" role="status"></div>`,`<button class="secondary" id="public-close">Закрыть</button><button class="secondary" id="public-refresh" hidden>Сверить текущие данные</button><button class="primary" id="public-save">Сохранить текст</button>`);
 const node=$('modal-root').querySelector('.modal'), alive=()=>sameSession()&&$('modal-root').querySelector('.modal')===node;
 $('public-close').onclick=close;
 if($('public-original'))$('public-original').onclick=async()=>{try{const m=await api(`/api/messages/${encodeURIComponent(latest.message_id)}`);if(alive()&&(!postgres||current())){$('public-original-text').textContent=m.text;show('public-original-text');}}catch(e){if(alive()&&(!postgres||current()))$('public-status').textContent=e.message;}};
 $('public-refresh').onclick=async()=>{const button=$('public-refresh');if(postgres&&(!alive()||button.disabled))return;button.disabled=true;try{if(!current())throw new Error('Параметры поиска изменились. Скопируйте свой ввод, обновите поиск и откройте вариант заново.');const data=await api(`/api/search?${query}`);if(!alive())return;if(!current())throw new Error('Параметры поиска изменились. Скопируйте свой ввод и обновите поиск.');const fresh=(data.results||[]).find(t=>String(t.term_id)===String(item.term_id));if(!fresh)throw new Error('Вариант больше не найден. Скопируйте свой ввод и обновите поиск.');latest=fresh;$('public-details').innerHTML=detail(fresh);$('public-comment').innerHTML=commentDetail(fresh);show('public-stale');$('public-stale').textContent='Сверьте ваш текст с текущими условиями и текстом на сервере ниже. Ваш ввод сохранён в поле. После проверки явно нажмите «Сохранить текст».';$('public-save').disabled=false;button.hidden=true;$('public-status').textContent='Текущие данные загружены; проверьте их перед сохранением.';}catch(e){if(alive())$('public-status').textContent=e.message;}finally{if(alive())button.disabled=false;}};
 $('public-save').onclick=async()=>{
  const button=$('public-save');
  if(postgres&&(!alive()||button.disabled))return;
  if(!current()){
   $('public-status').textContent='Параметры поиска изменились. Скопируйте свой ввод, обновите поиск и откройте вариант заново.';
   return;
  }
  const textarea=$('public-text'), submitted=textarea.value;
  button.disabled=true;
  if(postgres)textarea.readOnly=true;
  try{
   const result=await post(`/api/terms/${encodeURIComponent(item.term_id)}/public-text`,{
    date,version:latest.version,revision:latest.public_text?.revision??null,text:submitted,
   });
   if(!alive())return;
   if(!current()){
    $('public-status').textContent='Текст сохранён, но параметры поиска изменились. Обновите список.';
    return;
   }
   latest={...latest,version:result.version,public_text:{
    revision:result.revision,text:result.text,preview:result.preview,stale:result.stale,
    warnings:result.warnings,generated_signal:result.generated_signal,
   }};
   const index=(state.searchResults?.results||[]).findIndex(t=>String(t.term_id)===String(item.term_id));
   if(index>=0)state.searchResults.results[index]=latest;
   if(state.searchSelected.has(String(item.term_id)))state.searchSelected.set(String(item.term_id),latest);
   state.selectionRevision++;
   $('public-details').innerHTML=detail(latest);
   show('public-stale',false);
   $('public-status').textContent='Текст сохранён для этого варианта. Отправка и счёт не подтверждены.';
   const refreshing=refreshCards();
   request=state.searchRequest;
   const refreshed=await refreshing;
   if(!refreshed&&alive()&&(!postgres||current())){
    $('public-status').textContent='Текст сохранён, но список не обновился. Закройте окно и обновите список.';
    show('public-refresh');
   }
  }catch(e){
   if(!alive())return;
   $('public-status').textContent=e.message+(e.status===409?' Данные изменились; ваш ввод сохранён в поле. Сверьте текущие данные и явно сохраните текст заново.':' Ваш ввод сохранён в поле.');
   if(e.status===409||e.unknownWrite)show('public-refresh');
  }finally{
   if(postgres)textarea.readOnly=false;
   if(alive()&&$('public-refresh').hidden)button.disabled=false;
  }
 };
}

function searchControls(){return JSON.stringify(['date','search-input','source-filter','filter-group','filter-category','filter-duration','filter-min-rate','filter-rate','filter-rate-type','filter-rate-basis','filter-color','filter-vat'].map(id=>$(id).value));}
async function commonPreview(){
 const date=$('date').value, query=state.searchQuery, request=state.searchRequest, revision=state.selectionRevision, controls=state.searchControls, chosen=[...state.searchSelected.values()];
 if(!chosen.length)return;
 const previewError=message=>{const el=$('source-preview-error');if(el){el.textContent=message;el.hidden=!message;}else notice(message,true);};
 previewError('');
 const choice=++state.chooseRequest;
 const current=()=>date===$('date').value&&query===state.searchQuery&&request===state.searchRequest&&revision===state.selectionRevision&&controls===searchControls()&&choice===state.chooseRequest&&!$('search-view').hidden;
 if(!current()){previewError('Параметры поиска изменились. Обновите список и выберите предложения заново.');return;}
 if(chosen.some(t=>!t.version)){previewError('Не удалось проверить версии предложений. Обновите список.');return;}
 const payload={date,term_ids:chosen.map(t=>t.term_id),versions:Object.fromEntries(chosen.map(t=>[t.term_id,t.version])),revisions:Object.fromEntries(chosen.map(t=>[t.term_id,t.public_text?.revision??null])),comment_revisions:Object.fromEntries(chosen.map(t=>[t.term_id,t.client_comment?.revision??null]))};
 try{
  const fresh=await api(`/api/search?${query}`);
  if(!current())return;
  if(chosen.some(old=>{const item=(fresh.results||[]).find(x=>String(x.term_id)===String(old.term_id));return !item||JSON.stringify(item)!==JSON.stringify(old);})){previewError('Предложения изменились. Обновите список и выберите их заново.');return;}
  const preview=await post('/api/common-preview',payload);
  if(!current())return;
  const close=modal('Текст для отправки',`${previewWarnings(missingShareLinkWarnings(preview.warnings))}<label for="common-text" class="sr-only">Текст для копирования</label><textarea id="common-text" class="preview-text">${esc(preview.text)}</textarea><div id="common-status" role="status" class="helper"></div>`,`<button class="secondary" id="common-close">Закрыть</button><button class="primary" id="common-copy">Скопировать текст</button>`, 'Общий предпросмотр');
  const modalNode=$('modal-root').querySelector('.modal');
  const alive=()=>$('modal-root').querySelector('.modal')===modalNode;
  let copying=false;
  $('common-close').onclick=close;
  $('common-copy').onclick=async()=>{
   const button=$('common-copy');if(copying)return;copying=true;button.disabled=true;
   try{
    if(!current())throw new Error('Выбор или параметры поиска изменились. Обновите поиск и подготовьте текст заново.');
    const latest=await post('/api/common-preview',payload);
    if(!alive())return;
    if(!current()||latest.text!==preview.text||JSON.stringify(missingShareLinkWarnings(latest.warnings))!==JSON.stringify(missingShareLinkWarnings(preview.warnings)))throw new Error('Данные изменились. Обновите поиск и подготовьте текст заново.');
    await navigator.clipboard.writeText($('common-text').value);
    if(alive())$('common-status').textContent='Скопировано.';
   }catch(e){if(alive())$('common-status').textContent='Не удалось скопировать: '+e.message;}
   finally{copying=false;if(alive())button.disabled=false;}
  };
 }catch(e){if(current())previewError(e.message);}
}
async function chooseRecipient(){
 const date=$('date').value, query=state.searchQuery, request=state.searchRequest, revision=state.selectionRevision, chosen=[...state.searchSelected.values()];
 if(!chosen.length)return;
 const choice=++state.chooseRequest;
 const current=()=>date===$('date').value&&query===state.searchQuery&&request===state.searchRequest&&revision===state.selectionRevision&&choice===state.chooseRequest&&!$('search-view').hidden;
 try{
  const data=await api(`/api/chats?date=${encodeURIComponent(date)}`);
  if(!current())return;
  const recipients=(data.chats||[]).filter(c=>c.recipient&&!c.hidden);
  state.chat=null;
  const close=modal('Выберите получателя',`<p class="muted">Дата: ${esc(date)}. Для каждого выбранного варианта проверим очередь получателя. Подготовка не означает отправку.</p><div class="field"><label for="source-recipient">Чат-получатель</label><select id="source-recipient"><option value="">Выберите получателя</option>${recipients.map(c=>`<option value="${esc(c.id)}">${esc(c.name)} · ${esc(platformLabel(c.platform))}</option>`).join('')}</select></div><div id="source-error" class="notice error" role="alert" hidden></div>${recipients.length?'':'<p class="helper">Нет назначенных получателей.</p>'}`,`<button class="secondary" id="source-cancel">Отмена</button><button class="primary" id="source-check" ${recipients.length?'':'disabled'}>Проверить выбранные</button>`);
  const modalNode=$('modal-root').querySelector('.modal');
  const alive=()=>$('modal-root').querySelector('.modal')===modalNode;
  $('source-cancel').onclick=close;
  $('source-check').onclick=async()=>{
   const chat=recipients.find(c=>String(c.id)===$('source-recipient').value);
   if(!chat){$('source-error').textContent='Выберите получателя.';show('source-error');return;}
   $('source-check').disabled=true;$('source-recipient').disabled=true;
   try{
    const fresh=await api(`/api/search?${query}`);
    if(!alive())return;
    if(!current()){close();notice('Выбор, дата или поиск изменились. Выберите предложения заново.',true);return;}
    const queue=await api(`/api/tasks?date=${encodeURIComponent(date)}&chat_id=${encodeURIComponent(chat.id)}`);
    if(!alive())return;
    if(!current()){close();notice('Выбор, дата или поиск изменились. Выберите предложения заново.',true);return;}
    const cards=await api(`/api/search?${new URLSearchParams({date})}`);
    if(!alive())return;
    if(!current()){close();notice('Выбор, дата или поиск изменились. Выберите предложения заново.',true);return;}
    const selected=new Set(), report=[];
    const conflicting=new Set();
    for(const a of chosen)for(const b of chosen){
     if(a.term_id!==b.term_id&&a.company_id===b.company_id&&(a.invoice?.id||null)===(b.invoice?.id||null)&&(a.source_chat_id!==b.source_chat_id||a.message_id!==b.message_id)){conflicting.add(String(a.term_id));conflicting.add(String(b.term_id));}
    }
    for(const old of chosen){
     const current=(fresh.results||[]).find(x=>String(x.term_id)===String(old.term_id));
     const latest=(cards.results||[]).find(x=>String(x.term_id)===String(old.term_id));
     const matches=(queue.tasks||[]).filter(x=>String(x.term_id)===String(old.term_id));
     const task=matches.length===1?matches[0]:null;
     let result;
     if(!current||!latest||JSON.stringify(current)!==JSON.stringify(old)||JSON.stringify(latest)!==JSON.stringify(old))result='изменилось или больше не найдено; выберите заново';
     else if(!task||String(task.source_chat_id)!==String(old.source_chat_id)||String(task.company_id)!==String(old.company_id)||String(task.message_id)!==String(old.message_id)||task.date!==date)result='недоступно в очереди получателя';
     else if(normalized(task.status)!=='pending')result=(labels[normalized(task.status)]||'недоступно')+(task.reasons?.length?': '+task.reasons.map(r=>reasonLabels[r]||searchUnknownLabels[r]||r).join('; '):'');
     else if(conflicting.has(String(old.term_id)))result='несколько источников или сообщений для одной компании: выберите нужный вариант в очереди';
     else {selected.add(String(task.id));result='доступно и выбрано';}
     report.push(`${old.company} · вариант № ${old.term_id}: ${result}`);
    }
    close();state.chats=data.chats||[];state.chat=chat;state.tasks=queue.tasks||[];state.queueCards=new Map((cards.results||[]).map(t=>[String(t.term_id),t]));state.coverage=queue.coverage;state.loadedAt=stamp();state.selected=selected;state.tab='pending';state.type='all';state.searchSelected.clear();state.selectionRevision++;
    show('search-view',false);show('chats-view');show('overview',false);show('queue');
    $('nav-search').classList.remove('active');$('nav-search').removeAttribute('aria-current');$('nav-chats').classList.add('active');$('nav-chats').setAttribute('aria-current','page');
    renderQueue();
    const outcome=document.createElement('div');outcome.className='notice';outcome.setAttribute('role','status');outcome.innerHTML=`<strong>Проверка выбранных предложений для ${esc(chat.name)} · ${esc(date)}</strong><ul>${report.map(x=>`<li>${esc(x)}</li>`).join('')}</ul><p>Для текста проверьте выбранные позиции и нажмите «Предпросмотр».</p>`;$('queue').insertBefore(outcome,$('queue').querySelector('.type-filter'));
   }catch(e){if(!alive())return;if(!current()){close();notice('Выбор, дата или поиск изменились. Выберите предложения заново.',true);return;}$('source-error').textContent=e.message;show('source-error');$('source-check').disabled=false;$('source-recipient').disabled=false;}
  };
 }catch(e){if(current())notice(e.message,true);}
}
$('password-toggle').onclick=()=>{const visible=$('password').type==='password';$('password').type=visible?'text':'password';$('password-toggle').setAttribute('aria-pressed',String(visible));$('password-toggle').setAttribute('aria-label',visible?'Скрыть пароль':'Показать пароль');$('password-toggle').title=visible?'Скрыть пароль':'Показать пароль';$('password-eye-slash').hidden=!visible;};
$('login-form').onsubmit=async e=>{e.preventDefault();notice('');try{const s=await post('/api/login',{password:$('password').value});state.csrf=s.csrf||'';setSessionMode(s);$('password').value='';if($('password').type==='text')$('password-toggle').click();await enter();}catch(error){notice(error.message,true);}};
$('logout').onclick=async()=>{try{await post('/api/logout',{});if(state.chatMode){leaveChatSession();return;}clearCardDrafts();state.csrf='';show('app-view',false);show('logout',false);show('login-view');}catch(e){notice(e.message,true);}};
$('date').onchange=()=>{state.searchSelected.clear();state.selectionRevision++;state.searchQuery='';state.searchRequest++;state.sourceRequest++;state.searchResults=null;if(!$('search-view').hidden)return loadSources();if(!$('chats-view').hidden&&(!state.chatMode||state.offerQueue))return loadChats();};
$('nav-chats').onclick=()=>{
 if(state.offerSearch){state.searchRequest++;state.sourceRequest++;}
 show('chats-view');show('search-view',false);show('history-view',false);show('review-view',false);$('nav-review').classList.remove('active');$('nav-review').removeAttribute('aria-current');$('nav-history').classList.remove('active');$('nav-chats').classList.add('active');$('nav-search').classList.remove('active');$('nav-chats').setAttribute('aria-current','page');$('nav-search').removeAttribute('aria-current');return loadChats();};
$('nav-search').onclick=()=>{state.taskRequest++;show('chats-view',false);show('search-view');show('history-view',false);show('review-view',false);$('nav-review').classList.remove('active');$('nav-review').removeAttribute('aria-current');$('nav-history').classList.remove('active');$('nav-search').classList.add('active');$('nav-chats').classList.remove('active');$('nav-search').setAttribute('aria-current','page');$('nav-chats').removeAttribute('aria-current');return loadSources();};
$('nav-review').onclick=()=>{if(state.chatMode){state.taskRequest++;state.searchRequest++;state.sourceRequest++;}show('chats-view',false);show('search-view',false);show('history-view',false);show('review-view');for(const id of ['nav-chats','nav-search','nav-history']){$(id).classList.remove('active');$(id).removeAttribute('aria-current');}$('nav-review').classList.add('active');$('nav-review').setAttribute('aria-current','page');loadReview();};
$('refresh-review').onclick=loadReview;
async function loadReview(){
 const request=++state.reviewRequest,csrf=state.csrf;
 const current=()=>!state.chatMode||(state.csrf===csrf&&request===state.reviewRequest&&!$('review-view').hidden);
 setLoading($('review-results'));try{const data=await api('/api/review');if(!current())return;
 if(state.offerReview&&(!Array.isArray(data.documents)||!Array.isArray(data.document_issues)))throw new Error('Сервер вернул неполный список проверок.');const issues=data.document_issues||[],docs=data.documents||[];const issueLabels=reviewReasonLabels;const section=(title,entries)=>entries.length?`<div class="section-heading search-heading"><h3>${title} · ${entries.length}</h3></div>${entries.join('')}`:'';const issueCards=issues.map(x=>`<article class="task-card result"><h3>${esc(x.name||'Файл без названия')}</h3><p class="helper">${esc(x.recorded_at||'Дата записи не указана')} · ${x.company_id?'Компания № '+esc(x.company_id):'Компания не установлена'}</p><div class="reasons">${esc((x.reasons||[x.reason]).map(r=>issueLabels[r]||r).join('; '))}</div><p class="helper">${x.file_available?'Копия сохранена; связь с компанией и проверка карточки не подтверждены.':'Копия файла не сохранена: файл был недоступен.'}</p>${x.message_id?`<button class="link-button" data-message="${esc(x.message_id)}">Открыть исходное сообщение</button>`:''}</article>`);const docCards=docs.map(d=>`<article class="task-card result"><h3>${esc(d.name||'Карточка')} · ${esc(d.company||'Компания не указана')}</h3><p class="helper">ИНН ${esc(display(d.inn))} · ${esc(display(d.source_chat,'источник не указан'))} · ${esc(display(d.date,'дата не указана'))}</p><p class="helper">Статус связи с компанией: ${esc(verificationLabels[d.status]||display(d.status))}.</p><div class="reasons"><strong>Причина проверки:</strong> ${esc((d.reasons||[]).map(r=>reviewReasonLabels[r]||reasonLabels[r]||r).join('; ')||'причина не указана')}</div>${d.message_id?`<button class="link-button" data-message="${esc(d.message_id)}">Открыть исходное сообщение</button>`:''}</article>`);$('review-results').innerHTML=issues.length||docs.length?`<p class="helper">Обновлено: ${esc(stamp())}</p>`+section('Файлы без доступной копии или связи с компанией',issueCards)+section('Непроверенные карточки',docCards):'<div class="empty"><strong>Открытых вопросов по файлам нет</strong>Это относится только к загруженным данным.</div>';bindMessages($('review-results'));}catch(e){if(!current())return;$('review-results').innerHTML='';notice(e.message,true);}}
$('nav-history').onclick=()=>{
 if(state.chatMode){state.taskRequest++;state.searchRequest++;state.sourceRequest++;}
 show('chats-view',false);show('search-view',false);show('review-view',false);show('history-view');
 for(const id of ['nav-chats','nav-search','nav-review']){$(id).classList.remove('active');$(id).removeAttribute('aria-current');}
 $('nav-history').classList.add('active');$('nav-history').setAttribute('aria-current','page');
 return loadHistory();
};
async function loadHistory(){
 const request=++state.historyRequest, csrf=state.csrf;
 const current=()=>!state.chatMode||(state.csrf===csrf&&request===state.historyRequest&&!$('history-view').hidden);
 const target=$('history-results');
 setLoading(target);
 try{
  const data=await api('/api/history');
  if(!current())return;
  if(state.offerHistory&&!Array.isArray(data.sends))throw new Error('Сервер вернул неполную историю.');
  const sends=data.sends||[];
  const canCorrect=!state.chatMode||state.offerCorrection;
  const canRepeat=!state.chatMode||state.offerConfirm;
  target.innerHTML=sends.length?sends.map(x=>{
   const corrections=(x.corrections||[]).map(c=>`<p>${esc(c.recorded_at)} · ${c.cancels?'Отметка отменена: отправки не было':'Факт отправки сохранён'} · Причина: ${esc(c.reason)}</p>`).join('');
   const actions=[
    canCorrect?`<button class="link-button" data-correction="${esc(x.id)}">Исправить запись</button>`:'',
    canRepeat?`<button class="link-button" data-repeat="${esc(x.block_id)}">Записать повторную отправку</button>`:'',
   ].filter(Boolean).join(' · ');
   return `<article class="task-card result"><div class="task-title"><h3>Запись отправки № ${esc(x.id)}</h3><span class="pill sent">${esc(x.recorded_at||'')}</span></div><p class="helper">Блок № ${esc(x.block_id)} · ${x.term_id?'Вариант № '+esc(x.term_id):'Документ № '+esc(x.document_id)}</p><p class="helper">Фактическое время: ${esc(x.actual_time||'неизвестно')} · Фактический текст: ${x.actual_text?esc(x.actual_text):'неизвестен'}</p>${corrections?`<div class="reasons"><strong>Исправления записи</strong>${corrections}</div>`:''}${actions}</article>`;
  }).join(''):'<div class="empty"><strong>Записей пока нет</strong>Фактические отправки появятся здесь после подтверждения.</div>';
  const modalRoot=$('modal-root');
  let action=0;
  target.querySelectorAll('[data-correction]').forEach(button=>button.onclick=()=>{
   if(!current())return;
   action++;correction(button.dataset.correction);
  });
  target.querySelectorAll('[data-repeat]').forEach(button=>button.onclick=async()=>{
   if(!current())return;
   const started=++action, node=modalRoot.querySelector('.modal');
   const active=()=>current()&&action===started&&modalRoot.querySelector('.modal')===node;
   try{
    const block=await api(`/api/blocks/${encodeURIComponent(button.dataset.repeat)}`);
    if(!active())return;
    state.block={...block,repeatMode:true};
    state.chat={id:block.chat_id,name:block.chat};
    renderSend();
   }catch(e){if(active())notice(e.message,true);}
  });
 }catch(e){if(current()){target.innerHTML='';notice(e.message,true);}}
}

function correction(id){const close=modal('Исправить запись отправки',`<p class="muted">Запись № ${esc(id)} и исправление сохранятся в истории.</p><div class="field"><label for="correction-reason">Причина исправления</label><textarea id="correction-reason" rows="3" required></textarea></div><div class="check-row"><input type="checkbox" id="correction-cancel"><label for="correction-cancel">Отметка была ошибочной: фактической отправки не было</label></div><div id="correction-error" class="notice error" hidden></div>`,`<button class="secondary" id="cancel-correction">Отмена</button><button class="primary" id="save-correction">Сохранить исправление</button>`);const node=$('modal-root').querySelector('.modal'), csrf=state.csrf, button=$('save-correction');
 const current=()=>state.csrf===csrf&&!$('history-view').hidden&&$('modal-root').querySelector('.modal')===node;
 let saving=false;
 $('cancel-correction').onclick=close;button.onclick=async()=>{if(saving||!current())return;const reason=$('correction-reason').value.trim();if(!reason){$('correction-error').textContent='Укажите причину.';show('correction-error');return;}saving=true;button.disabled=true;try{await post('/api/correction',{send_id:Number(id),reason,cancels:$('correction-cancel').checked});if(!current())return;close();notice('Исправление записано.');loadHistory();}catch(e){if(current()){$('correction-error').textContent=e.message;show('correction-error');}}finally{if(current()){saving=false;button.disabled=false;}}};}
async function loadSources(){const request=++state.sourceRequest;const date=$('date').value;const previous=$('source-filter').value;$('source-filter').disabled=true;$('source-help').textContent='Загружаем источники…';state.searchRequest++;setLoading($('search-results'),'Загружаем предложения…');try{const data=await api(`/api/sources?date=${encodeURIComponent(date)}`);if(request!==state.sourceRequest)return;const sources=data.sources||[];$('source-filter').innerHTML='<option value="">Все источники</option>'+sources.map(x=>`<option value="${esc(x.id)}">${esc(x.name)} · ${esc(platformLabel(x.platform))} · ${esc(x.count)}</option>`).join('');if(sources.some(x=>String(x.id)===previous))$('source-filter').value=previous;$('source-filter').disabled=false;$('source-help').textContent=sources.length?'Источники, приславшие предложения в выбранный день; число — количество вариантов.':'За эту дату активных предложений от источников нет.';await search();}catch(e){if(request!==state.sourceRequest)return;$('source-filter').innerHTML='<option value="">Все источники</option>';$('source-filter').disabled=true;$('source-help').textContent='Не удалось загрузить источники.';$('search-results').innerHTML='';notice(e.message,true);}}
$('go-recipients').onclick=()=>$('nav-chats').click();
$('create-offer').onclick=createOffer;
$('withdrawn-offers').onclick=showWithdrawn;
$('refresh-sources').onclick=async()=>{if(hasUnsavedCardChanges()){notice('Сначала сохраните изменения карточки, затем обновите список.',true);return;}const button=$('refresh-sources');button.disabled=true;try{await loadSources();}finally{button.disabled=false;}};
$('source-filter').onchange=search;
$('search-type').onchange=()=>{state.searchSelected.clear();state.selectionRevision++;renderSearch();};
$('search-form').onsubmit=e=>{e.preventDefault();search();};
document.addEventListener('click',e=>{document.querySelectorAll('details.file-info[open]').forEach(info=>{if(!info.contains(e.target))info.open=false;});});
document.addEventListener('keydown',e=>{if(e.key!=='Escape')return;const open=document.querySelectorAll('details.file-info[open]');if(open.length){open.forEach(info=>{info.open=false;});return;}if($('modal-root').firstChild)$('modal-root').querySelector('.close').click();});
function setupTheme(){
 const select=$('theme-select'), key='trading.theme';
 const system=window.matchMedia('(prefers-color-scheme: dark)');
 let preference='system';
 try{const saved=localStorage.getItem(key);if(['system','light','dark'].includes(saved))preference=saved;}catch{}
 const apply=()=>{document.documentElement.dataset.theme=preference==='system'?(system.matches?'dark':'light'):preference;select.value=preference;};
 select.onchange=()=>{preference=select.value;try{localStorage.setItem(key,preference);}catch{}apply();};
 if(system.addEventListener)system.addEventListener('change',()=>{if(preference==='system')apply();});
 apply();
}
setupTheme();
boot();

window.addEventListener('beforeunload',warnUnsavedCards);
window.addEventListener('pagehide',persistCardDrafts);
