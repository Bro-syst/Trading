"""Position-specific questions backed only by independent local checks."""
import json
import uuid


def bank_issue(card):
    bank = card['bank']
    if not bank['bik'] or not bank['account']:
        code, description = 'missing_bank', 'Не указаны БИК или счёт'
    else:
        from platform_pg_position_validation import validate_bank
        try:
            validate_bank(bank)
            return None
        except ValueError:
            code, description = 'bank_unverified', 'Банковские реквизиты требуют проверки'
    return {'code': code, 'description': description, 'blocking': True, 'source_refs': []}


def ensure_bank_question(db, store, task_id, draft):
    position_id = draft['position_id']
    if not bank_issue(draft['card']):
        return
    if db.execute('SELECT 1 FROM question_checks WHERE task_id=? AND position_id=? AND check_code=?',
                  (task_id, position_id, 'bank')).fetchone():
        return
    question = {'id': str(uuid.uuid4()), 'position_ids': [position_id],
                'text': 'Уточните БИК и расчётный счёт и проверьте реквизиты.',
                'state': 'open', 'source_refs': [], 'file_refs': [], 'blocking': False}
    db.execute('INSERT INTO questions VALUES (?,?,?)', (task_id, question['id'], store.encode(question)))
    db.execute('INSERT INTO question_checks VALUES (?,?,?,?)', (task_id, question['id'], position_id, 'bank'))


def project_question(db, task_id, question):
    result = dict(question)
    result['blocking'] = False
    result['blocking_issue'] = None
    if result['state'] != 'open' or len(result['position_ids']) != 1:
        return result
    link = db.execute('SELECT position_id,check_code FROM question_checks WHERE task_id=? AND id=?',
                      (task_id, result['id'])).fetchone()
    if not link or link['position_id'] != result['position_ids'][0] or link['check_code'] != 'bank':
        return result
    row = db.execute('SELECT data FROM drafts WHERE task_id=? AND id=?', (task_id, link['position_id'])).fetchone()
    if row:
        issue = bank_issue(json.loads(row[0])['card'])
        result['blocking_issue'] = issue
        result['blocking'] = issue is not None
    return result
