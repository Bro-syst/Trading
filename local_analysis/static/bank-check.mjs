/* The check key of a settlement account, the same rule as web_core.bank_key_status (it checks the key only,
   not that the bank or the account exists). Shown as information while the operator types; it never blocks. */
export function bankKeyStatus(bik, account) {
  if (!/^[0-9]{9}$/.test(String(bik ?? '')) || !/^[0-9]{20}$/.test(String(account ?? ''))) return 'unchecked';
  if (!['405', '406', '407', '408'].includes(account.slice(0, 3))) return 'unsupported';
  const digits = bik.slice(-3) + account;
  const sum = [...digits].reduce((total, digit, index) => total + Number(digit) * [7, 1, 3][index % 3], 0);
  return sum % 10 === 0 ? 'valid' : 'invalid';
}

const TEXT = {
  unchecked: ['idle', 'БИК и расчётный счёт обязательны. Ключ счёта проверится, когда введены БИК (9 цифр) и счёт (20 цифр).'],
  valid: ['ok', 'Ключ счёта совпадает.'],
  invalid: ['warn', 'Ключ счёта не совпадает: проверьте БИК и номер счёта. Это предупреждение, запись не блокируется.'],
  unsupported: ['warn', 'Тип счёта не поддерживается проверкой ключа. Это предупреждение, запись не блокируется.'],
};

/** {state, tone, text} for the note under the bank fields. */
export function bankNote(bik, account) {
  const state = bankKeyStatus(bik, account);
  return {state, tone: TEXT[state][0], text: TEXT[state][1]};
}

// A mismatch the operator saved anyway is recorded for the server, which keeps such a decision with the card.
const DECISIONS = {
  invalid: {kind: 'mismatch_reviewed', reason: 'Ключ счёта не совпал; реквизиты сохранены как указаны оператором'},
  unsupported: {kind: 'unsupported_reviewed', reason: 'Тип счёта не поддерживается проверкой ключа; реквизиты сохранены как указаны оператором'},
};

/** The decision to record for a saved bank with a mismatch or an unsupported account, or null when none is needed. */
export function automaticBankDecision(bank, now = new Date()) {
  const rule = DECISIONS[bank?.check];
  if (!rule || bank.decision || !bank.bik || !bank.account) return null;
  return {kind: rule.kind, bik: bank.bik, account: bank.account, actor_ref: 'local-operator', reason: rule.reason,
    source: 'Форма заявки: предупреждение о ключе показано оператору', decided_at: now.toISOString()};
}
