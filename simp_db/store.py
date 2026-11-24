"""Хранилище «Базы рынка»: схема SQLite, миграция прежней базы, справочник групп, поиск, экспорт и импорт.

Только стандартная библиотека. Все изменения идут через транзакции; записи не удаляются, а архивируются.
"""
import contextlib
import datetime as dt
import json
import re
import shutil
import sqlite3
import uuid
from pathlib import Path

SCHEMA_VERSION = 5
EXPORT_FORMAT = 'market-base-export'
EXPORT_VERSION = 1
COLORS = ('green', 'yellow', 'red', 'unknown')
STATUSES = ('actual', 'check', 'archive')
# «Тип запроса» — внутренняя пометка карточки (значения те же, что в основной системе). В текст для получателя она не попадает.
REQUEST_TYPES = ('receive_payment', 'send_payment')
DEFAULT_REQUEST_TYPE = 'receive_payment'
REQUEST_TYPE_LABEL = {'receive_payment': 'Получить оплату', 'send_payment': 'Отправить оплату'}
PLATFORMS = ('telegram', 'whatsapp', 'other')
MAX_LIMIT = 1000
# Условия НДС совпадают со списком основной системы (web_core.VAT_VALUES). Пустое значение означает «не указан».
VAT_VALUES = ('НДС 22%', 'НДС 20%', 'НДС 10%', 'НДС 7%', 'НДС 5%', 'НДС 0%', 'Безотчёт', 'Без НДС')


class ValidationError(Exception):
    """Неверные входные данные (HTTP 400)."""


class NotFound(Exception):
    """Запись не найдена (HTTP 404)."""


class Conflict(Exception):
    """Запись с такими данными уже есть (HTTP 409)."""


def norm(value):
    """Строка для поиска и сравнения: регистр, «ё» и пробелы не различаются."""
    return ' '.join(str(value if value is not None else '').lower().replace('ё', 'е').split())


def normalize_vat(value):
    """Приводит запись к значению списка («22%», «с НДС 22» → «НДС 22%»). Неоднозначное не угадывается: возвращает None."""
    text = norm(value)
    if text in ('', 'не указан'):
        return ''
    exact = {norm(v): v for v in VAT_VALUES}
    exact.update({norm(v.removeprefix('НДС ')): v for v in VAT_VALUES[:6]})
    if text in exact:
        return exact[text]
    match = re.fullmatch(r'(?:с\s*)?ндс\s*(22|20|10|7|5|0)\s*%?', text)
    return f'НДС {match.group(1)}%' if match else None


STOP_WORDS = {'организация', 'организацию', 'организации', 'компания', 'компанию', 'компании', 'фирма', 'фирму', 'найти', 'ищу',
              'с', 'со', 'и', 'в', 'на', 'по', 'для', 'или'}
ENDINGS = ('ыми', 'ими', 'ого', 'его', 'ому', 'ему', 'ами', 'ями', 'ые', 'ие', 'ых', 'их', 'ой', 'ий', 'ый', 'ая', 'яя', 'ую', 'юю',
           'ом', 'ем', 'ам', 'ям', 'ов', 'ев', 'ей', 'ах', 'ях', 'ы', 'и', 'а', 'я', 'у', 'ю', 'е', 'о', 'ь', 'й')


def stem(word):
    """Грубое отсечение русского окончания: «строительными» и «строительные» дают одну основу."""
    if len(word) < 6:
        return word
    for ending in sorted(ENDINGS, key=len, reverse=True):
        if word.endswith(ending) and len(word) - len(ending) >= 4:
            return word[:-len(ending)]
    return word


def search_tokens(query):
    """Слова запроса: без служебных слов и окончаний. Если остались одни служебные слова, ищем по ним как есть."""
    words = norm(query).split()
    meaningful = [w for w in words if w not in STOP_WORDS] or words
    return [stem(w) for w in meaningful]


def now():
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')


def new_uid():
    return uuid.uuid4().hex


SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE chats (
    id INTEGER PRIMARY KEY, uid TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL, name_norm TEXT NOT NULL UNIQUE,
    platform TEXT NOT NULL DEFAULT 'telegram' CHECK (platform IN ('telegram','whatsapp','other')),
    note TEXT NOT NULL DEFAULT '', archived INTEGER NOT NULL DEFAULT 0 CHECK (archived IN (0,1)),
    created_at TEXT NOT NULL
);
CREATE TABLE companies (
    id INTEGER PRIMARY KEY, uid TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL, name_norm TEXT NOT NULL, inn TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
    UNIQUE (name_norm, inn)
);
CREATE INDEX companies_inn ON companies(inn);
CREATE TABLE groups (
    id INTEGER PRIMARY KEY, uid TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL, name_norm TEXT NOT NULL UNIQUE,
    builtin INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL
);
CREATE TABLE group_aliases (
    id INTEGER PRIMARY KEY, group_id INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    alias TEXT NOT NULL, alias_norm TEXT NOT NULL, UNIQUE (alias_norm)
);
CREATE TABLE offers (
    id INTEGER PRIMARY KEY, uid TEXT NOT NULL UNIQUE,
    chat_id INTEGER NOT NULL REFERENCES chats(id), company_id INTEGER NOT NULL REFERENCES companies(id),
    date TEXT NOT NULL, request_type TEXT NOT NULL DEFAULT 'receive_payment' CHECK (request_type IN ('receive_payment','send_payment')),
    vat TEXT NOT NULL DEFAULT '', min_amount TEXT NOT NULL DEFAULT '',
    payment_terms TEXT NOT NULL DEFAULT '',
    color TEXT NOT NULL DEFAULT 'unknown' CHECK (color IN ('green','yellow','red','unknown')),
    status TEXT NOT NULL DEFAULT 'check' CHECK (status IN ('actual','check','archive')),
    source_ref TEXT NOT NULL DEFAULT '', raw_text TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '',
    supersedes_id INTEGER REFERENCES offers(id), checked_at TEXT,
    search_text TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE INDEX offers_date ON offers(date);
CREATE INDEX offers_chat ON offers(chat_id);
CREATE INDEX offers_company ON offers(company_id);
CREATE TABLE offer_rates (
    id INTEGER PRIMARY KEY, offer_id INTEGER NOT NULL REFERENCES offers(id) ON DELETE CASCADE,
    position INTEGER NOT NULL, percent REAL, delivery TEXT NOT NULL DEFAULT ''
);
CREATE INDEX offer_rates_offer ON offer_rates(offer_id);
CREATE TABLE offer_groups (
    offer_id INTEGER NOT NULL REFERENCES offers(id) ON DELETE CASCADE,
    group_id INTEGER NOT NULL REFERENCES groups(id), PRIMARY KEY (offer_id, group_id)
);
CREATE INDEX offer_groups_group ON offer_groups(group_id);
CREATE TABLE offer_files (
    id INTEGER PRIMARY KEY, uid TEXT NOT NULL UNIQUE,
    offer_id INTEGER NOT NULL REFERENCES offers(id) ON DELETE CASCADE,
    name TEXT NOT NULL, rel_path TEXT NOT NULL UNIQUE, mime TEXT NOT NULL DEFAULT '',
    size INTEGER NOT NULL, sha256 TEXT NOT NULL, created_at TEXT NOT NULL, removed_at TEXT
);
CREATE INDEX offer_files_offer ON offer_files(offer_id);
CREATE TABLE offer_days (
    offer_id INTEGER NOT NULL REFERENCES offers(id) ON DELETE CASCADE, day TEXT NOT NULL, marked_at TEXT NOT NULL,
    PRIMARY KEY (offer_id, day)
);
CREATE INDEX offer_days_day ON offer_days(day);
CREATE TABLE audit_log (
    id INTEGER PRIMARY KEY, at TEXT NOT NULL, entity TEXT NOT NULL, entity_id INTEGER, action TEXT NOT NULL, data TEXT NOT NULL
);
"""


class Connection(sqlite3.Connection):
    """Соединение, знающее папку вложений (нужна только для проверки наличия файлов)."""
    files_root = None


def connect(path, files_root=None):
    conn = sqlite3.connect(str(path), timeout=30, factory=Connection)
    conn.row_factory = sqlite3.Row
    conn.isolation_level = None  # транзакции открываются явно
    conn.execute('PRAGMA foreign_keys=ON')
    conn.files_root = Path(files_root) if files_root else None
    return conn


@contextlib.contextmanager
def transaction(conn):
    conn.execute('BEGIN IMMEDIATE')
    try:
        yield conn
    except BaseException:
        conn.execute('ROLLBACK')
        raise
    else:
        conn.execute('COMMIT')


def audit(conn, entity, entity_id, action, data):
    conn.execute('INSERT INTO audit_log(at,entity,entity_id,action,data) VALUES (?,?,?,?,?)',
                 (now(), entity, entity_id, action, json.dumps(data, ensure_ascii=False)))


# ---------------------------------------------------------------- инициализация и миграция

def _tables(conn):
    return {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _is_legacy(conn):
    if 'offers' not in _tables(conn):
        return False
    return 'payload' in {row[1] for row in conn.execute('PRAGMA table_info(offers)')}


def load_catalog(conn, catalog_path):
    """Добавляет группы и синонимы из catalog.json; существующие не меняет."""
    data = json.loads(Path(catalog_path).read_text(encoding='utf-8'))
    for item in data['groups']:
        group = conn.execute('SELECT id FROM groups WHERE name_norm=?', (norm(item['name']),)).fetchone()
        if group is None:
            group_id = conn.execute('INSERT INTO groups(uid,name,name_norm,builtin,created_at) VALUES (?,?,?,1,?)',
                                    (new_uid(), item['name'], norm(item['name']), now())).lastrowid
        else:
            group_id = group['id']
        for alias in item.get('aliases', []):
            conn.execute('INSERT OR IGNORE INTO group_aliases(group_id,alias,alias_norm) VALUES (?,?,?)',
                         (group_id, alias, norm(alias)))


def init_db(path, catalog_path, seed_path=None):
    """Создаёт или обновляет базу. Возвращает отчёт: что сделано и сколько записей перенесено."""
    path = Path(path)
    report = {'created': not path.exists(), 'migrated_legacy': 0, 'seeded': 0, 'unmapped_groups': [], 'backup': None}
    conn = connect(path)
    try:
        version = conn.execute('PRAGMA user_version').fetchone()[0]
        legacy = _is_legacy(conn)
        if version > SCHEMA_VERSION:
            raise RuntimeError(f'База создана более новой версией (схема {version}); обновите приложение.')
        existing = _tables(conn)
        if existing and not legacy and 'offers' not in existing:
            raise RuntimeError('Файл не похож на базу «Базы рынка» (нет таблицы предложений); укажите другой файл через --db.')
        if 2 <= version < SCHEMA_VERSION and not legacy:
            conn.close()
            for step in range(version, SCHEMA_VERSION):
                MIGRATIONS[step](path, report)
            return report
        if version >= SCHEMA_VERSION and not legacy:
            return report
        if legacy:
            backup = path.with_name(path.name + '.before-v2.bak')
            if not backup.exists():
                conn.close()
                shutil.copy2(path, backup)
                conn = connect(path)
            report['backup'] = str(backup)
        with transaction(conn):
            if legacy:
                conn.execute('ALTER TABLE offers RENAME TO legacy_offers')
            for statement in SCHEMA.split(';\n'):
                if statement.strip():
                    conn.execute(statement)
            conn.execute("INSERT INTO meta(key,value) VALUES ('created_at',?)", (now(),))
            load_catalog(conn, catalog_path)
            if legacy:
                rows = [json.loads(row[0]) for row in conn.execute('SELECT payload FROM legacy_offers ORDER BY id')]
                report['migrated_legacy'], report['unmapped_groups'] = import_legacy(conn, rows)
            elif seed_path and Path(seed_path).exists():
                rows = json.loads(Path(seed_path).read_text(encoding='utf-8'))
                report['seeded'], report['unmapped_groups'] = import_legacy(conn, rows)
            conn.execute(f'PRAGMA user_version={SCHEMA_VERSION}')
    finally:
        conn.close()
    return report


def _backup(path, suffix, report):
    backup = Path(path).with_name(Path(path).name + f'.before-{suffix}.bak')
    if backup.exists():  # копия другой базы или прежней попытки: старую не затираем
        backup = backup.with_name(backup.name[:-4] + '-' + dt.datetime.now().strftime('%Y%m%d%H%M%S') + '.bak')
    shutil.copy2(path, backup)
    report['backup'] = str(backup)


def _migrate_2_to_3(path, report):
    """Схема 3: вложения-файлы и список условий НДС. Значения НДС приводятся к списку только при однозначном совпадении."""
    _backup(path, 'v3', report)
    conn = connect(path)
    try:
        with transaction(conn):
            conn.execute("""CREATE TABLE IF NOT EXISTS offer_files (
                id INTEGER PRIMARY KEY, uid TEXT NOT NULL UNIQUE, offer_id INTEGER NOT NULL REFERENCES offers(id) ON DELETE CASCADE,
                name TEXT NOT NULL, rel_path TEXT NOT NULL UNIQUE, mime TEXT NOT NULL DEFAULT '', size INTEGER NOT NULL,
                sha256 TEXT NOT NULL, created_at TEXT NOT NULL, removed_at TEXT)""")
            conn.execute('CREATE INDEX IF NOT EXISTS offer_files_offer ON offer_files(offer_id)')
            changed = 0
            for row in conn.execute("SELECT id, vat FROM offers WHERE vat<>''").fetchall():
                normalized = normalize_vat(row['vat'])
                if normalized is not None and normalized != row['vat']:
                    conn.execute('UPDATE offers SET vat=? WHERE id=?', (normalized, row['id']))
                    changed += 1
            reindex(conn)
            conn.execute('PRAGMA user_version=3')
        report['vat_normalized'] = changed
    finally:
        conn.close()


def _migrate_3_to_4(path, report):
    """Схема 4: дни актуальности. Каждое предложение остаётся актуальным в день своей даты; остальное отмечается вручную."""
    _backup(path, 'v4', report)
    conn = connect(path)
    try:
        with transaction(conn):
            conn.execute("""CREATE TABLE IF NOT EXISTS offer_days (
                offer_id INTEGER NOT NULL REFERENCES offers(id) ON DELETE CASCADE, day TEXT NOT NULL, marked_at TEXT NOT NULL,
                PRIMARY KEY (offer_id, day))""")
            conn.execute('CREATE INDEX IF NOT EXISTS offer_days_day ON offer_days(day)')
            conn.execute('INSERT OR IGNORE INTO offer_days(offer_id, day, marked_at) SELECT id, date, created_at FROM offers')
            conn.execute('PRAGMA user_version=4')
    finally:
        conn.close()


def _migrate_4_to_5(path, report):
    """Схема 5: «Тип запроса» (получить или отправить оплату). Все прежние карточки получают значение по умолчанию «Получить оплату»."""
    _backup(path, 'v5', report)
    conn = connect(path)
    try:
        with transaction(conn):
            if 'request_type' not in [row['name'] for row in conn.execute('PRAGMA table_info(offers)')]:
                conn.execute("ALTER TABLE offers ADD COLUMN request_type TEXT NOT NULL DEFAULT 'receive_payment' "
                             "CHECK (request_type IN ('receive_payment','send_payment'))")
            conn.execute('PRAGMA user_version=5')
    finally:
        conn.close()


MIGRATIONS = {2: _migrate_2_to_3, 3: _migrate_3_to_4, 4: _migrate_4_to_5}


def import_legacy(conn, rows):
    """Переносит записи первой версии (канал, компания, ставки) в нормализованные таблицы без потерь.

    Канал становится чатом, ставки сохраняют исходные формулировки, группы сопоставляются только
    по явным синонимам справочника; остальные остаются отдельными группами для ручного решения.
    """
    created_groups = set()
    count = 0
    for row in rows:
        chat_id = get_or_create_chat(conn, row.get('channel') or 'Без чата', 'other')
        company_id = get_or_create_company(conn, row.get('company') or 'Без названия', row.get('inn') or '')
        group_ids = []
        for name in row.get('groups') or []:
            before = conn.execute('SELECT COUNT(*) FROM groups').fetchone()[0]
            group_ids.append(get_or_create_group(conn, name))
            if conn.execute('SELECT COUNT(*) FROM groups').fetchone()[0] > before:
                created_groups.add(name)
        rates = []
        for rate in row.get('rates') or []:
            percent = rate.get('percent')
            rates.append({'percent': percent if isinstance(percent, (int, float)) else None, 'delivery': str(rate.get('delivery') or '')})
        color = row.get('status') if row.get('status') in COLORS else 'unknown'
        save_offer(conn, {
            'date': row.get('date') or dt.date.today().isoformat(), 'chat_id': chat_id, 'company_id': company_id,
            'groups': group_ids, 'rates': rates, 'vat': row.get('vat') or '', 'min_amount': row.get('min_amount') or '',
            'payment_terms': row.get('payment') or '', 'color': color, 'status': 'check',
            'source_ref': row.get('source') or '', 'raw_text': row.get('raw') or row.get('terms') or '',
            'note': row.get('note') or '',
        }, actor='migration', lenient_vat=True)
        count += 1
    return count, sorted(created_groups)


# ---------------------------------------------------------------- справочники

def _int(value, field):
    """Целое число из запроса; всё остальное (строки, списки, огромные значения) — понятная ошибка, а не сбой."""
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ValidationError(f'«{field}» должно быть целым числом')
    try:
        number = int(value)
    except ValueError:
        raise ValidationError(f'«{field}» должно быть целым числом')
    if abs(number) > 2 ** 62:
        raise ValidationError(f'«{field}» слишком велико')
    return number


def _text(value, field, limit, required=False):
    value = '' if value is None else value
    if not isinstance(value, str):
        raise ValidationError(f'Поле «{field}» должно быть строкой')
    value = value.strip()
    if required and not value:
        raise ValidationError(f'Укажите «{field}»')
    if len(value) > limit:
        raise ValidationError(f'Поле «{field}» длиннее {limit} символов')
    return value


def get_or_create_chat(conn, name, platform=None):
    name = _text(name, 'чат', 200, required=True)
    row = conn.execute('SELECT id FROM chats WHERE name_norm=?', (norm(name),)).fetchone()
    if row:
        return row['id']
    if platform not in PLATFORMS:
        platform = 'telegram'
    chat_id = conn.execute('INSERT INTO chats(uid,name,name_norm,platform,created_at) VALUES (?,?,?,?,?)',
                           (new_uid(), name, norm(name), platform, now())).lastrowid
    audit(conn, 'chat', chat_id, 'create', {'name': name, 'platform': platform})
    return chat_id


def _inn(value):
    value = _text(value, 'ИНН', 20)
    if value and not re.fullmatch(r'\d{10}|\d{12}', value):
        raise ValidationError('ИНН состоит из 10 или 12 цифр; оставьте пустым, если он не указан')
    return value


def get_or_create_company(conn, name, inn=''):
    name, inn = _text(name, 'компания', 300, required=True), _inn(inn)
    row = conn.execute('SELECT id FROM companies WHERE name_norm=? AND inn=?', (norm(name), inn)).fetchone()
    if row:
        return row['id']
    company_id = conn.execute('INSERT INTO companies(uid,name,name_norm,inn,created_at) VALUES (?,?,?,?,?)',
                              (new_uid(), name, norm(name), inn, now())).lastrowid
    audit(conn, 'company', company_id, 'create', {'name': name, 'inn': inn})
    return company_id


def get_or_create_group(conn, name):
    name = _text(name, 'группа', 200, required=True)
    key = norm(name)
    row = conn.execute('SELECT id FROM groups WHERE name_norm=?', (key,)).fetchone()
    if row:
        return row['id']
    row = conn.execute('SELECT group_id FROM group_aliases WHERE alias_norm=?', (key,)).fetchone()
    if row:
        return row['group_id']
    group_id = conn.execute('INSERT INTO groups(uid,name,name_norm,builtin,created_at) VALUES (?,?,?,0,?)',
                            (new_uid(), name, key, now())).lastrowid
    audit(conn, 'group', group_id, 'create', {'name': name})
    return group_id


def list_chats(conn):
    rows = conn.execute("""SELECT c.*, COUNT(o.id) AS offers, MAX(o.date) AS last_date,
        SUM(CASE WHEN o.status='archive' THEN 1 ELSE 0 END) AS archived_offers
        FROM chats c LEFT JOIN offers o ON o.chat_id=c.id GROUP BY c.id ORDER BY c.archived, c.name_norm""").fetchall()
    return [{'id': r['id'], 'uid': r['uid'], 'name': r['name'], 'platform': r['platform'], 'note': r['note'],
             'archived': bool(r['archived']), 'offers': r['offers'], 'archived_offers': r['archived_offers'] or 0,
             'last_date': r['last_date']} for r in rows]


def save_chat(conn, payload, chat_id=None):
    if not isinstance(payload, dict):
        raise ValidationError('Ожидается объект')
    with transaction(conn):
        if chat_id is None:
            name = _text(payload.get('name'), 'название чата', 200, required=True)
            if conn.execute('SELECT 1 FROM chats WHERE name_norm=?', (norm(name),)).fetchone():
                raise Conflict('Чат с таким названием уже есть')
            platform = payload.get('platform', 'telegram')
            if platform not in PLATFORMS:
                raise ValidationError('Платформа: telegram, whatsapp или other')
            chat_id = conn.execute('INSERT INTO chats(uid,name,name_norm,platform,note,created_at) VALUES (?,?,?,?,?,?)',
                                   (new_uid(), name, norm(name), platform, _text(payload.get('note'), 'заметка', 2000), now())).lastrowid
            audit(conn, 'chat', chat_id, 'create', {'name': name})
        else:
            row = conn.execute('SELECT * FROM chats WHERE id=?', (chat_id,)).fetchone()
            if not row:
                raise NotFound('Чат не найден')
            name = _text(payload.get('name', row['name']), 'название чата', 200, required=True)
            other = conn.execute('SELECT id FROM chats WHERE name_norm=? AND id<>?', (norm(name), chat_id)).fetchone()
            if other:
                raise Conflict('Чат с таким названием уже есть')
            platform = payload.get('platform', row['platform'])
            if platform not in PLATFORMS:
                raise ValidationError('Платформа: telegram, whatsapp или other')
            archived = 1 if payload.get('archived', bool(row['archived'])) else 0
            conn.execute('UPDATE chats SET name=?,name_norm=?,platform=?,note=?,archived=? WHERE id=?',
                         (name, norm(name), platform, _text(payload.get('note', row['note']), 'заметка', 2000), archived, chat_id))
            audit(conn, 'chat', chat_id, 'update', {k: payload[k] for k in ('name', 'platform', 'note', 'archived') if k in payload})
            reindex(conn, chat_id=chat_id)
    return next(c for c in list_chats(conn) if c['id'] == chat_id)


def list_companies(conn, q=''):
    rows = conn.execute("""SELECT co.*, COUNT(o.id) AS offers, MAX(o.date) AS last_date
        FROM companies co LEFT JOIN offers o ON o.company_id=co.id GROUP BY co.id ORDER BY co.name_norm""").fetchall()
    tokens = norm(q).split()
    result = []
    for r in rows:
        hay = norm(r['name'] + ' ' + r['inn'] + ' ' + r['note'])
        if all(t in hay for t in tokens):
            result.append({'id': r['id'], 'uid': r['uid'], 'name': r['name'], 'inn': r['inn'], 'note': r['note'],
                           'offers': r['offers'], 'last_date': r['last_date']})
    return result


def company_detail(conn, company_id):
    row = conn.execute('SELECT * FROM companies WHERE id=?', (company_id,)).fetchone()
    if not row:
        raise NotFound('Компания не найдена')
    same_inn = []
    if row['inn']:
        same_inn = [{'id': r['id'], 'name': r['name']} for r in conn.execute(
            'SELECT id,name FROM companies WHERE inn=? AND id<>? ORDER BY name_norm', (row['inn'], company_id))]
    offers = list_offers(conn, {'company_id': company_id, 'include_archived': '1', 'limit': MAX_LIMIT})['items']
    return {'id': row['id'], 'uid': row['uid'], 'name': row['name'], 'inn': row['inn'], 'note': row['note'],
            'same_inn': same_inn, 'offers': offers}


def save_company(conn, payload, company_id):
    if not isinstance(payload, dict):
        raise ValidationError('Ожидается объект')
    row = conn.execute('SELECT * FROM companies WHERE id=?', (company_id,)).fetchone()
    if not row:
        raise NotFound('Компания не найдена')
    name = _text(payload.get('name', row['name']), 'компания', 300, required=True)
    inn = _inn(payload.get('inn', row['inn']))
    note = _text(payload.get('note', row['note']), 'заметка', 2000)
    with transaction(conn):
        if conn.execute('SELECT 1 FROM companies WHERE name_norm=? AND inn=? AND id<>?', (norm(name), inn, company_id)).fetchone():
            raise Conflict('Такая компания (название и ИНН) уже есть; объединять записи нужно вручную')
        conn.execute('UPDATE companies SET name=?,name_norm=?,inn=?,note=? WHERE id=?', (name, norm(name), inn, note, company_id))
        audit(conn, 'company', company_id, 'update', {'name': name, 'inn': inn, 'note': note})
        reindex(conn, company_id=company_id)
    return {'id': company_id, 'name': name, 'inn': inn, 'note': note}


def list_groups(conn):
    groups = conn.execute("""SELECT g.*, COUNT(og.offer_id) AS offers FROM groups g
        LEFT JOIN offer_groups og ON og.group_id=g.id GROUP BY g.id ORDER BY g.builtin DESC, g.name_norm""").fetchall()
    aliases = {}
    for a in conn.execute('SELECT group_id, alias FROM group_aliases ORDER BY alias_norm'):
        aliases.setdefault(a['group_id'], []).append(a['alias'])
    return [{'id': g['id'], 'uid': g['uid'], 'name': g['name'], 'builtin': bool(g['builtin']),
             'aliases': aliases.get(g['id'], []), 'offers': g['offers']} for g in groups]


def save_group(conn, payload, group_id=None):
    if not isinstance(payload, dict):
        raise ValidationError('Ожидается объект')
    aliases = payload.get('aliases')
    if aliases is not None and (not isinstance(aliases, list) or len(aliases) > 100):
        raise ValidationError('Синонимы: список до 100 элементов')
    with transaction(conn):
        if group_id is None:
            name = _text(payload.get('name'), 'название группы', 200, required=True)
            if conn.execute('SELECT 1 FROM groups WHERE name_norm=?', (norm(name),)).fetchone():
                raise Conflict('Группа с таким названием уже есть')
            group_id = conn.execute('INSERT INTO groups(uid,name,name_norm,builtin,created_at) VALUES (?,?,?,0,?)',
                                    (new_uid(), name, norm(name), now())).lastrowid
            audit(conn, 'group', group_id, 'create', {'name': name})
        else:
            row = conn.execute('SELECT * FROM groups WHERE id=?', (group_id,)).fetchone()
            if not row:
                raise NotFound('Группа не найдена')
            name = _text(payload.get('name', row['name']), 'название группы', 200, required=True)
            if conn.execute('SELECT 1 FROM groups WHERE name_norm=? AND id<>?', (norm(name), group_id)).fetchone():
                raise Conflict('Группа с таким названием уже есть')
            conn.execute('UPDATE groups SET name=?,name_norm=? WHERE id=?', (name, norm(name), group_id))
            audit(conn, 'group', group_id, 'update', {'name': name})
        if aliases is not None:
            conn.execute('DELETE FROM group_aliases WHERE group_id=?', (group_id,))
            for alias in aliases:
                alias = _text(alias, 'синоним', 200)
                if not alias:
                    continue
                taken = conn.execute('SELECT group_id FROM group_aliases WHERE alias_norm=?', (norm(alias),)).fetchone()
                if taken and taken['group_id'] != group_id:
                    raise Conflict(f'Синоним «{alias}» уже относится к другой группе')
                conn.execute('INSERT OR IGNORE INTO group_aliases(group_id,alias,alias_norm) VALUES (?,?,?)', (group_id, alias, norm(alias)))
        reindex(conn, group_id=group_id)
    return next(g for g in list_groups(conn) if g['id'] == group_id)


def merge_groups(conn, source_id, target_id):
    """Объединяет группу в другую: связи предложений и синонимы переносятся, название исходной становится синонимом."""
    if source_id == target_id:
        raise ValidationError('Выберите другую группу')
    with transaction(conn):
        source = conn.execute('SELECT * FROM groups WHERE id=?', (source_id,)).fetchone()
        target = conn.execute('SELECT * FROM groups WHERE id=?', (target_id,)).fetchone()
        if not source or not target:
            raise NotFound('Группа не найдена')
        conn.execute('INSERT OR IGNORE INTO offer_groups(offer_id,group_id) SELECT offer_id,? FROM offer_groups WHERE group_id=?', (target_id, source_id))
        conn.execute('DELETE FROM offer_groups WHERE group_id=?', (source_id,))
        conn.execute('UPDATE group_aliases SET group_id=? WHERE group_id=?', (target_id, source_id))
        conn.execute('INSERT OR IGNORE INTO group_aliases(group_id,alias,alias_norm) VALUES (?,?,?)', (target_id, source['name'], source['name_norm']))
        conn.execute('DELETE FROM groups WHERE id=?', (source_id,))
        audit(conn, 'group', target_id, 'merge', {'from': source['name'], 'into': target['name']})
        reindex(conn, group_id=target_id)
    return next(g for g in list_groups(conn) if g['id'] == target_id)


# ---------------------------------------------------------------- предложения

def _offer_row(conn, offer_id):
    return conn.execute('SELECT * FROM offers WHERE id=?', (offer_id,)).fetchone()


def _clean_vat(value, current, lenient):
    text = _text(value, 'НДС', 200)
    normalized = normalize_vat(text)
    if normalized is not None:
        return normalized
    if lenient or (current and text == current):
        return text  # прежнее нестандартное значение не теряется, пока его не заменят вручную
    raise ValidationError('НДС: выберите значение из списка (' + ', '.join(VAT_VALUES) + ') или оставьте пустым')


def _clean_rates(rates):
    if rates is None:
        return []
    if not isinstance(rates, list) or len(rates) > 30:
        raise ValidationError('Ставки: список до 30 строк')
    result = []
    for item in rates:
        if not isinstance(item, dict):
            raise ValidationError('Ставка: объект {percent, delivery}')
        percent = item.get('percent')
        if isinstance(percent, str):
            text = percent.strip().replace(',', '.').replace('%', '').strip()
            percent = float(text) if re.fullmatch(r'-?\d+(\.\d+)?', text) else None if not text else 'bad'
        if percent == 'bad' or (percent is not None and (isinstance(percent, bool) or not isinstance(percent, (int, float)) or not -1000 < percent < 1000)):
            raise ValidationError('Ставка должна быть числом процентов или пустой')
        delivery = _text(item.get('delivery'), 'срок', 300)
        if percent is None and not delivery:
            continue
        result.append({'percent': percent, 'delivery': delivery})
    return result


def clean_offer(conn, payload, partial_from=None, lenient_vat=False):
    """Проверяет входные данные и приводит ссылки на чат, компанию и группы к идентификаторам (создавая недостающие)."""
    if not isinstance(payload, dict):
        raise ValidationError('Ожидается объект')
    base = partial_from or {}
    get = lambda key, default='': payload.get(key, base.get(key, default))
    date = _text(get('date'), 'дата', 10, required=True)
    try:
        if dt.date.fromisoformat(date).isoformat() != date:
            raise ValueError
    except ValueError:
        raise ValidationError('Дата в формате ГГГГ-ММ-ДД')
    color = get('color', 'unknown')
    status = get('status', 'check')
    request_type = get('request_type', DEFAULT_REQUEST_TYPE)
    if request_type in (None, ''):  # необязательное поле: пустое значение — значение по умолчанию
        request_type = DEFAULT_REQUEST_TYPE
    if request_type not in REQUEST_TYPES:
        raise ValidationError('Тип запроса: receive_payment (получить оплату) или send_payment (отправить оплату)')
    if color not in COLORS:
        raise ValidationError('Светофор: green, yellow, red или unknown')
    if status not in STATUSES:
        raise ValidationError('Статус: actual, check или archive')
    if 'chat_id' in payload and payload['chat_id'] is not None:
        chat_id = _int(payload['chat_id'], 'chat_id')
        if not conn.execute('SELECT 1 FROM chats WHERE id=?', (chat_id,)).fetchone():
            raise ValidationError('Чат не найден')
    elif payload.get('chat_name'):
        chat_id = get_or_create_chat(conn, payload['chat_name'], payload.get('chat_platform'))
    elif base.get('chat_id'):
        chat_id = base['chat_id']
    else:
        raise ValidationError('Укажите чат')
    if payload.get('company_id') is not None:
        company_id = _int(payload['company_id'], 'company_id')
        if not conn.execute('SELECT 1 FROM companies WHERE id=?', (company_id,)).fetchone():
            raise ValidationError('Компания не найдена')
    elif payload.get('company_name'):
        company_id = get_or_create_company(conn, payload['company_name'], payload.get('inn', ''))
    elif base.get('company_id'):
        company_id = base['company_id']
    else:
        raise ValidationError('Укажите компанию')
    raw_groups = payload.get('groups', base.get('groups', []))
    if not isinstance(raw_groups, list) or len(raw_groups) > 50:
        raise ValidationError('Группы: список до 50 элементов')
    group_ids = []
    for item in raw_groups:
        if isinstance(item, int) and not isinstance(item, bool):
            if not conn.execute('SELECT 1 FROM groups WHERE id=?', (item,)).fetchone():
                raise ValidationError('Группа не найдена')
            group_ids.append(item)
        elif isinstance(item, str) and item.strip():
            group_ids.append(get_or_create_group(conn, item))
        else:
            raise ValidationError('Группа: номер или название')
    return {
        'date': date, 'request_type': request_type, 'chat_id': chat_id, 'company_id': company_id, 'groups': list(dict.fromkeys(group_ids)),
        'rates': _clean_rates(payload.get('rates', base.get('rates'))),
        'vat': _clean_vat(get('vat'), base.get('vat'), lenient_vat), 'min_amount': _text(get('min_amount'), 'минимальная сумма', 200),
        'payment_terms': _text(get('payment_terms'), 'условия приёма оплат', 5000), 'color': color, 'status': status,
        'source_ref': _text(get('source_ref'), 'источник', 500), 'raw_text': _text(get('raw_text'), 'исходный текст', 20000),
        'note': _text(get('note'), 'примечание', 5000),
    }


def _search_text(conn, offer_id):
    row = conn.execute("""SELECT o.*, c.name AS chat_name, co.name AS company_name, co.inn AS inn
        FROM offers o JOIN chats c ON c.id=o.chat_id JOIN companies co ON co.id=o.company_id WHERE o.id=?""", (offer_id,)).fetchone()
    groups = [g['name'] for g in conn.execute('SELECT g.name FROM offer_groups og JOIN groups g ON g.id=og.group_id WHERE og.offer_id=?', (offer_id,))]
    rates = [f"{r['percent'] if r['percent'] is not None else ''} {r['delivery']}" for r in conn.execute('SELECT * FROM offer_rates WHERE offer_id=?', (offer_id,))]
    return norm(' '.join([row['company_name'], row['inn'], row['chat_name'], *groups, row['vat'], row['min_amount'], row['payment_terms'],
                          row['raw_text'], row['note'], row['source_ref'], *rates]))


def reindex(conn, offer_id=None, chat_id=None, company_id=None, group_id=None):
    if offer_id is not None:
        ids = [offer_id]
    elif chat_id is not None:
        ids = [r[0] for r in conn.execute('SELECT id FROM offers WHERE chat_id=?', (chat_id,))]
    elif company_id is not None:
        ids = [r[0] for r in conn.execute('SELECT id FROM offers WHERE company_id=?', (company_id,))]
    elif group_id is not None:
        ids = [r[0] for r in conn.execute('SELECT offer_id FROM offer_groups WHERE group_id=?', (group_id,))]
    else:
        ids = [r[0] for r in conn.execute('SELECT id FROM offers')]
    for identifier in ids:
        conn.execute('UPDATE offers SET search_text=? WHERE id=?', (_search_text(conn, identifier), identifier))


def _write_children(conn, offer_id, data):
    conn.execute('DELETE FROM offer_rates WHERE offer_id=?', (offer_id,))
    conn.execute('DELETE FROM offer_groups WHERE offer_id=?', (offer_id,))
    for position, rate in enumerate(data['rates']):
        conn.execute('INSERT INTO offer_rates(offer_id,position,percent,delivery) VALUES (?,?,?,?)',
                     (offer_id, position, rate['percent'], rate['delivery']))
    for group_id in data['groups']:
        conn.execute('INSERT OR IGNORE INTO offer_groups(offer_id,group_id) VALUES (?,?)', (offer_id, group_id))


def save_offer(conn, payload, offer_id=None, supersedes_id=None, actor='ui', lenient_vat=False, dry_run=False):
    """Создаёт предложение или правит существующее. Старые значения правки сохраняются в журнале."""
    if not isinstance(payload, dict):
        raise ValidationError('Ожидается объект')
    own = conn.in_transaction
    if dry_run and own:
        raise RuntimeError('Пробное сохранение нельзя вкладывать в чужую транзакцию')
    context = contextlib.nullcontext() if own else transaction(conn)
    with context:
        before = None
        if offer_id is not None:
            row = _offer_row(conn, offer_id)
            if not row:
                raise NotFound('Предложение не найдено')
            before = offer_detail(conn, offer_id)
            payload = dict(payload)
            if 'chat_id' not in payload and 'chat_name' not in payload:
                payload['chat_id'] = row['chat_id']
            if 'company_id' not in payload and 'company_name' not in payload:
                payload['company_id'] = row['company_id']
            base = {k: row[k] for k in row.keys()}
            base['groups'] = [g['id'] for g in before['groups']]
            base['rates'] = before['rates']
            data = clean_offer(conn, payload, partial_from=base, lenient_vat=lenient_vat)
        else:
            if supersedes_id is not None:
                supersedes_id = _int(supersedes_id, 'supersedes_id')
            if supersedes_id is not None and not _offer_row(conn, supersedes_id):
                raise ValidationError('Предложение для повтора не найдено')
            data = clean_offer(conn, payload, lenient_vat=lenient_vat)
        stamp = now()
        checked_at = stamp if data['status'] == 'actual' else (before['checked_at'] if before and data['status'] != 'check' else None)
        columns = ('chat_id', 'company_id', 'date', 'request_type', 'vat', 'min_amount', 'payment_terms', 'color', 'status', 'source_ref', 'raw_text', 'note')
        if offer_id is None:
            offer_id = conn.execute(
                f"INSERT INTO offers(uid,{','.join(columns)},supersedes_id,checked_at,created_at,updated_at) VALUES (?,{','.join('?' * len(columns))},?,?,?,?)",
                (new_uid(), *[data[c] for c in columns], supersedes_id, checked_at, stamp, stamp)).lastrowid
            action = 'create'
            conn.execute('INSERT INTO offer_days(offer_id,day,marked_at) VALUES (?,?,?)', (offer_id, data['date'], stamp))
            if supersedes_id is not None:  # новая версия заменяет прежнюю на этот день
                conn.execute('DELETE FROM offer_days WHERE offer_id=? AND day=?', (supersedes_id, data['date']))
        else:
            conn.execute(f"UPDATE offers SET {','.join(c + '=?' for c in columns)},checked_at=?,updated_at=? WHERE id=?",
                         (*[data[c] for c in columns], checked_at, stamp, offer_id))
            action = 'update'
        _write_children(conn, offer_id, data)
        if action == 'update' and before and before['date'] != data['date']:
            # Исправили дату карточки: день, полученный по прежней дате, переезжает на новую (другие отметки не трогаем).
            if conn.execute('SELECT 1 FROM offer_days WHERE offer_id=? AND day=?', (offer_id, data['date'])).fetchone():
                conn.execute('DELETE FROM offer_days WHERE offer_id=? AND day=?', (offer_id, before['date']))
            else:
                conn.execute('UPDATE offer_days SET day=? WHERE offer_id=? AND day=?', (data['date'], offer_id, before['date']))
        conn.execute('UPDATE offers SET search_text=? WHERE id=?', (_search_text(conn, offer_id), offer_id))
        if action == 'update':
            audit(conn, 'offer', offer_id, 'update', {'actor': actor, 'before': {k: before[k] for k in ('date', 'request_type', 'vat', 'min_amount', 'payment_terms', 'color', 'status', 'source_ref', 'raw_text', 'note')},
                                                     'before_rates': before['rates'], 'before_groups': [g['name'] for g in before['groups']]})
        else:
            audit(conn, 'offer', offer_id, 'create', {'actor': actor, 'supersedes_id': supersedes_id})
        if dry_run:
            # Пробный режим: те же проверки и тот же текст карточки, но ничего не записывается (включая новые чаты, компании, группы).
            preview = offer_detail(conn, offer_id)
            conn.execute('ROLLBACK')
            conn.execute('BEGIN IMMEDIATE')
            if action == 'create':
                preview['id'] = preview['uid'] = None
            preview['dry_run'] = True
            return preview
    return offer_detail(conn, offer_id)


def _hydrate(conn, rows):
    if len(rows) > 400:  # старые версии SQLite принимают не больше 999 параметров
        return [item for start in range(0, len(rows), 400) for item in _hydrate(conn, rows[start:start + 400])]
    ids = [r['id'] for r in rows]
    if not ids:
        return []
    marks = ','.join('?' * len(ids))
    groups, rates, files, days = {}, {}, {}, {}
    for r in conn.execute(f'SELECT offer_id, day FROM offer_days WHERE offer_id IN ({marks}) ORDER BY day DESC', ids):
        days.setdefault(r['offer_id'], []).append(r['day'])
    for r in conn.execute(f'SELECT * FROM offer_files WHERE offer_id IN ({marks}) AND removed_at IS NULL ORDER BY id', ids):
        present = None
        if conn.files_root is not None:
            present = (Path(conn.files_root) / r['rel_path']).is_file()
        files.setdefault(r['offer_id'], []).append({'id': r['id'], 'uid': r['uid'], 'name': r['name'], 'mime': r['mime'], 'size': r['size'],
                                                    'sha256': r['sha256'], 'created_at': r['created_at'], 'present': present})
    for r in conn.execute(f'SELECT og.offer_id, g.id, g.name FROM offer_groups og JOIN groups g ON g.id=og.group_id WHERE og.offer_id IN ({marks}) ORDER BY g.name_norm', ids):
        groups.setdefault(r['offer_id'], []).append({'id': r['id'], 'name': r['name']})
    for r in conn.execute(f'SELECT offer_id, percent, delivery FROM offer_rates WHERE offer_id IN ({marks}) ORDER BY offer_id, position', ids):
        rates.setdefault(r['offer_id'], []).append({'percent': r['percent'], 'delivery': r['delivery']})
    items = [{
        'id': r['id'], 'uid': r['uid'], 'date': r['date'], 'request_type': r['request_type'],
        'chat': {'id': r['chat_id'], 'name': r['chat_name'], 'platform': r['chat_platform']},
        'company': {'id': r['company_id'], 'name': r['company_name'], 'inn': r['inn']},
        'groups': groups.get(r['id'], []), 'rates': rates.get(r['id'], []), 'files': files.get(r['id'], []), 'days': days.get(r['id'], []),
        'vat': r['vat'], 'min_amount': r['min_amount'], 'payment_terms': r['payment_terms'], 'color': r['color'], 'status': r['status'],
        'source_ref': r['source_ref'], 'raw_text': r['raw_text'], 'note': r['note'], 'supersedes_id': r['supersedes_id'],
        'checked_at': r['checked_at'], 'created_at': r['created_at'], 'updated_at': r['updated_at'],
    } for r in rows]
    for item in items:  # вычисляемые поля: в базе не хранятся
        item['client_text'] = client_text(item)
        item['full_text'] = full_text(item)
    return items


def add_file(conn, offer_id, name, rel_path, mime, size, sha256):
    """Записывает в базу сведения о сохранённом файле (сам файл лежит в папке вложений)."""
    if not _offer_row(conn, offer_id):
        raise NotFound('Предложение не найдено')
    with transaction(conn):
        file_id = conn.execute('INSERT INTO offer_files(uid,offer_id,name,rel_path,mime,size,sha256,created_at) VALUES (?,?,?,?,?,?,?,?)',
                               (new_uid(), offer_id, name, rel_path, mime, size, sha256, now())).lastrowid
        audit(conn, 'offer', offer_id, 'file_add', {'name': name, 'path': rel_path, 'sha256': sha256})
    return next(f for f in offer_detail(conn, offer_id)['files'] if f['id'] == file_id)


def get_file(conn, file_id):
    row = conn.execute('SELECT * FROM offer_files WHERE id=? AND removed_at IS NULL', (file_id,)).fetchone()
    if not row:
        raise NotFound('Файл не найден')
    return row


def remove_file(conn, file_id):
    """Файл отвязывается от предложения; на диске он остаётся (ничего не удаляется)."""
    row = get_file(conn, file_id)
    with transaction(conn):
        conn.execute('UPDATE offer_files SET removed_at=? WHERE id=?', (now(), file_id))
        audit(conn, 'offer', row['offer_id'], 'file_remove', {'name': row['name'], 'path': row['rel_path']})
    return {'ok': True, 'offer_id': row['offer_id']}


COLOR_LABEL = {'green': '🟢 зелёный', 'yellow': '🟡 жёлтый', 'red': '🔴 красный'}


def _percent(value):
    return None if value is None else f'{value:g}%'


def client_text(o):
    """Текст карточки в том виде, в котором предложение отправляют получателю (как «Текст для клиента» основной системы).

    Служебное (чат, дата, источник, исходный текст, примечание) сюда не входит: оно есть в full_text.
    Ничего не выводится из текста — только то, что заполнено.
    """
    lines = [f"{o['company']['name']} — ИНН {o['company']['inn'] or 'не указан'}"]
    lines.append('НДС: ' + ((o['vat'] or 'не указан').removeprefix('НДС ')))
    rates = o['rates']
    if not rates:
        lines.append('Цена: на согласовании')
    elif len(rates) == 1:
        lines.append('Цена: ' + (_percent(rates[0]['percent']) or 'на согласовании'))
        if rates[0]['delivery']:
            lines.append('Выдача: ' + rates[0]['delivery'])
    else:
        for number, rate in enumerate(rates, 1):
            parts = ['цена ' + (_percent(rate['percent']) or 'на согласовании')]
            if rate['delivery']:
                parts.append('выдача: ' + rate['delivery'])
            lines.append(f'Вариант {number}: ' + ' · '.join(parts))
    if o['groups']:
        lines.append('Назначение: ' + '; '.join(g['name'] for g in o['groups']))
    if o['min_amount']:
        lines.append('Минимальная сумма: ' + o['min_amount'])
    if o['payment_terms']:
        lines.append('Приём оплат: ' + o['payment_terms'])
    lines.append('Светофор: ' + COLOR_LABEL.get(o['color'], 'не указан'))
    return '\n'.join(lines)


def full_text(o):
    """Текст карточки для себя: то же, что для получателя, плюс источник, исходный текст и примечание."""
    service = [f"Дата: {o['date']}", f"Чат: {o['chat']['name']}", f"Источник: {o['source_ref'] or 'не указан'}"]
    if o['raw_text']:
        service.insert(0, 'Исходный текст: ' + o['raw_text'])
    if o['note']:
        service.insert(1 if o['raw_text'] else 0, 'Примечание: ' + o['note'])
    return client_text(o) + '\n\n' + '\n'.join(service)


BASE_SELECT = """SELECT o.*, c.name AS chat_name, c.platform AS chat_platform, co.name AS company_name, co.inn AS inn
    FROM offers o JOIN chats c ON c.id=o.chat_id JOIN companies co ON co.id=o.company_id"""


def offer_detail(conn, offer_id):
    rows = conn.execute(BASE_SELECT + ' WHERE o.id=?', (offer_id,)).fetchall()
    if not rows:
        raise NotFound('Предложение не найдено')
    item = _hydrate(conn, rows)[0]
    item['history'] = [{'id': r['id'], 'date': r['date'], 'created_at': r['created_at']} for r in conn.execute(
        'SELECT id,date,created_at FROM offers WHERE company_id=? AND id<>? ORDER BY date DESC, id DESC', (item['company']['id'], offer_id))]
    return item


def _day(value):
    try:
        if isinstance(value, str) and dt.date.fromisoformat(value).isoformat() == value:
            return value
    except ValueError:
        pass
    raise ValidationError('День в формате ГГГГ-ММ-ДД')


def set_offer_day(conn, offer_id, day, active=True):
    """Отмечает предложение актуальным в день (или снимает отметку). Повторная отметка ничего не меняет."""
    _day(day)
    if not _offer_row(conn, offer_id):
        raise NotFound('Предложение не найдено')
    with transaction(conn):
        if active:
            changed = conn.execute('INSERT OR IGNORE INTO offer_days(offer_id,day,marked_at) VALUES (?,?,?)', (offer_id, day, now())).rowcount
        else:
            changed = conn.execute('DELETE FROM offer_days WHERE offer_id=? AND day=?', (offer_id, day)).rowcount
        if changed:
            audit(conn, 'offer', offer_id, 'day_add' if active else 'day_remove', {'day': day})
    return offer_detail(conn, offer_id)


def mark_days(conn, offer_ids, day, active=True):
    """Отмечает выбранные предложения актуальными в день (или снимает отметку одним действием — для отмены переноса)."""
    _day(day)
    if (not isinstance(offer_ids, list) or not offer_ids or len(offer_ids) > MAX_LIMIT
            or not all(isinstance(i, int) and not isinstance(i, bool) and abs(i) <= 2 ** 62 for i in offer_ids)):
        raise ValidationError('Нужен непустой список номеров предложений')
    ids = list(dict.fromkeys(offer_ids))
    with transaction(conn):
        known = set()
        for start in range(0, len(ids), 400):  # старые версии SQLite принимают не больше 999 параметров
            chunk = ids[start:start + 400]
            known |= {r[0] for r in conn.execute(f"SELECT id FROM offers WHERE id IN ({','.join('?' * len(chunk))})", chunk)}
        if known != set(ids):
            raise NotFound('Предложение не найдено')
        changed = 0
        for offer_id in ids:
            if active:
                changed += conn.execute('INSERT OR IGNORE INTO offer_days(offer_id,day,marked_at) VALUES (?,?,?)', (offer_id, day, now())).rowcount
            else:
                changed += conn.execute('DELETE FROM offer_days WHERE offer_id=? AND day=?', (offer_id, day)).rowcount
        if changed:
            audit(conn, 'day', None, 'mark' if active else 'unmark', {'day': day, 'offer_ids': ids, 'count': changed})
    return {'day': day, 'count': changed, 'active': active}


def carry_day(conn, source_day, target_day, dry_run=True):
    """Переносит в день все неархивные предложения, актуальные в другой день. Уже отмеченные пропускаются."""
    _day(source_day), _day(target_day)
    if source_day == target_day:
        raise ValidationError('Выберите другой день для переноса')
    select = """SELECT d.offer_id FROM offer_days d JOIN offers o ON o.id=d.offer_id
        WHERE d.day=? AND o.status<>'archive' AND NOT EXISTS (SELECT 1 FROM offer_days t WHERE t.offer_id=d.offer_id AND t.day=?)"""
    ids = [r[0] for r in conn.execute(select, (source_day, target_day))]
    if not dry_run and ids:
        with transaction(conn):
            stamp = now()
            conn.executemany('INSERT OR IGNORE INTO offer_days(offer_id,day,marked_at) VALUES (?,?,?)', [(i, target_day, stamp) for i in ids])
            audit(conn, 'day', None, 'carry', {'from': source_day, 'to': target_day, 'count': len(ids)})
    return {'dry_run': dry_run, 'from': source_day, 'to': target_day, 'count': len(ids)}


def list_days(conn, limit=60):
    """Дни, в которых есть неархивные предложения, с их числом (новые первыми)."""
    rows = conn.execute("""SELECT d.day, COUNT(*) AS offers FROM offer_days d JOIN offers o ON o.id=d.offer_id
        WHERE o.status<>'archive' GROUP BY d.day ORDER BY d.day DESC LIMIT ?""", (limit,)).fetchall()
    return [{'day': r['day'], 'offers': r['offers']} for r in rows]


def _number(value, field):
    if value in (None, ''):
        return None
    try:
        return float(str(value).replace(',', '.'))
    except ValueError:
        raise ValidationError(f'«{field}» должно быть числом')


def list_offers(conn, filters):
    """Отбор предложений: структурные фильтры в SQL, текстовый поиск с группами и синонимами в Python."""
    where, args = [], []
    for key, column in (('chat_id', 'o.chat_id'), ('company_id', 'o.company_id')):
        if filters.get(key) not in (None, ''):
            where.append(f'{column}=?')
            args.append(_int(filters[key], key))
    if filters.get('group_id') not in (None, ''):
        where.append('EXISTS (SELECT 1 FROM offer_groups og WHERE og.offer_id=o.id AND og.group_id=?)')
        args.append(_int(filters['group_id'], 'group_id'))
    for key in ('color', 'status'):
        if filters.get(key):
            allowed = COLORS if key == 'color' else STATUSES
            if filters[key] not in allowed:
                raise ValidationError(f'Недопустимое значение «{key}»')
            where.append(f'o.{key}=?')
            args.append(filters[key])
    if filters.get('request_type'):
        if filters['request_type'] not in REQUEST_TYPES:
            raise ValidationError('Недопустимое значение «request_type»')
        where.append('o.request_type=?')
        args.append(filters['request_type'])
    if not filters.get('status') and filters.get('include_archived') not in ('1', 'true', True):
        where.append("o.status<>'archive'")
    if filters.get('date_from'):
        where.append('o.date>=?')
        args.append(filters['date_from'])
    if filters.get('date_to'):
        where.append('o.date<=?')
        args.append(filters['date_to'])
    day, scope = filters.get('day') or '', filters.get('scope') or 'all'
    if day:
        _day(day)
        if scope not in ('in', 'out', 'all'):
            raise ValidationError('scope: in, out или all')
        if scope == 'in':
            where.append('EXISTS (SELECT 1 FROM offer_days d WHERE d.offer_id=o.id AND d.day=?)')
            args.append(day)
        elif scope == 'out':
            where.append('NOT EXISTS (SELECT 1 FROM offer_days d WHERE d.offer_id=o.id AND d.day=?)')
            args.append(day)
    if filters.get('not_day'):  # ещё не перенесённые: актуальны в другой день, но не в этот
        where.append('NOT EXISTS (SELECT 1 FROM offer_days d2 WHERE d2.offer_id=o.id AND d2.day=?)')
        args.append(_day(filters['not_day']))
    low, high = _number(filters.get('rate_min'), 'ставка от'), _number(filters.get('rate_max'), 'ставка до')
    if low is not None:
        where.append('EXISTS (SELECT 1 FROM offer_rates r WHERE r.offer_id=o.id AND r.percent>=?)')
        args.append(low)
    if high is not None:
        where.append('EXISTS (SELECT 1 FROM offer_rates r WHERE r.offer_id=o.id AND r.percent<=?)')
        args.append(high)
    sql = BASE_SELECT + (' WHERE ' + ' AND '.join(where) if where else '') + ' ORDER BY o.date DESC, o.id DESC'
    rows = conn.execute(sql, args).fetchall()
    tokens = search_tokens(filters.get('q', ''))
    matches = {}
    if tokens:
        rows, matches = _text_filter(conn, rows, tokens)
    total = len(rows)
    try:
        limit = max(1, min(int(filters.get('limit') or 200), MAX_LIMIT))
        offset = max(0, int(filters.get('offset') or 0))
    except ValueError:
        raise ValidationError('limit и offset — целые числа')
    page = rows[offset:offset + limit]
    items = _hydrate(conn, page)
    for item in items:
        if item['id'] in matches:
            item['match'] = matches[item['id']]
    return {'items': items, 'total': total, 'limit': limit, 'offset': offset}


def _text_filter(conn, rows, tokens):
    """Каждое слово запроса должно найтись в тексте предложения либо в названии или синониме его группы."""
    token_groups, aliases_of = {}, {}
    for token in tokens:
        found = {}
        like = '%' + token.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'  # % и _ в запросе — обычные символы
        for r in conn.execute("""SELECT g.id, g.name, a.alias FROM groups g LEFT JOIN group_aliases a ON a.group_id=g.id
                                 WHERE g.name_norm LIKE ? ESCAPE '\\' OR a.alias_norm LIKE ? ESCAPE '\\'""", (like, like)):
            found.setdefault(r['id'], r['name'])
            if r['alias'] and token in norm(r['alias']) and token not in norm(r['name']):
                aliases_of.setdefault(r['id'], set()).add(r['alias'])
        token_groups[token] = found

    def best_alias(group_id, token):
        # Синоним, объясняющий больше всего слов запроса; при равенстве — более короткий, чтобы результат не «прыгал».
        options = sorted(aliases_of.get(group_id, ()), key=lambda alias: (-sum(t in norm(alias) for t in tokens), len(alias), alias))
        return next((alias for alias in options if token in norm(alias)), None)

    ids = [r['id'] for r in rows]
    offer_groups = {}
    for start in range(0, len(ids), 500):
        chunk = ids[start:start + 500]
        for r in conn.execute(f"SELECT offer_id, group_id FROM offer_groups WHERE offer_id IN ({','.join('?' * len(chunk))})", chunk):
            offer_groups.setdefault(r['offer_id'], set()).add(r['group_id'])
    kept, matches = [], {}
    for r in rows:
        reasons, ok = [], True
        for token in tokens:
            hit = None
            fields = (('компания', norm(r['company_name'] + ' ' + r['inn'])), ('чат', norm(r['chat_name'])), ('условия', norm(r['vat'] + ' ' + r['min_amount'] + ' ' + r['payment_terms'])),
                      ('исходный текст', norm(r['raw_text'])), ('примечание', norm(r['note'])), ('источник', norm(r['source_ref'])))
            for label, text in fields:
                if token in text:
                    hit = label
                    break
            if hit is None and token in r['search_text']:
                hit = 'ставки и группы'
            group_hit = next(((gid, token_groups[token][gid]) for gid in offer_groups.get(r['id'], ()) if gid in token_groups[token]), None)
            if group_hit:
                name, via = token_groups[token][group_hit[0]], best_alias(group_hit[0], token)
                reasons.append(f'группа «{name}»' + (f' (синоним «{via}»)' if via else ''))
            elif hit:
                reasons.append(hit)
            else:
                ok = False
                break
        if ok:
            kept.append(r)
            best = {}
            for reason in reasons:  # одна группа, найденная и по названию, и по синониму, показывается один раз — с синонимом
                key = reason.split(' (синоним')[0]
                if key not in best or len(reason) > len(best[key]):
                    best[key] = reason
            matches[r['id']] = list(best.values())
    return kept, matches


# ---------------------------------------------------------------- экспорт и импорт

def export_all(conn):
    chats = [dict(r) for r in conn.execute('SELECT uid,name,platform,note,archived,created_at FROM chats ORDER BY id')]
    companies = [dict(r) for r in conn.execute('SELECT uid,name,inn,note,created_at FROM companies ORDER BY id')]
    aliases = {}
    for a in conn.execute('SELECT group_id, alias FROM group_aliases ORDER BY id'):
        aliases.setdefault(a['group_id'], []).append(a['alias'])
    groups = [{'uid': g['uid'], 'name': g['name'], 'builtin': bool(g['builtin']), 'aliases': aliases.get(g['id'], [])}
              for g in conn.execute('SELECT * FROM groups ORDER BY id')]
    offers = []
    for r in conn.execute("""SELECT o.*, c.uid AS chat_uid, co.uid AS company_uid, p.uid AS supersedes_uid FROM offers o
        JOIN chats c ON c.id=o.chat_id JOIN companies co ON co.id=o.company_id LEFT JOIN offers p ON p.id=o.supersedes_id ORDER BY o.id"""):
        offers.append({
            'uid': r['uid'], 'chat_uid': r['chat_uid'], 'company_uid': r['company_uid'], 'date': r['date'],
            'group_uids': [g[0] for g in conn.execute('SELECT g.uid FROM offer_groups og JOIN groups g ON g.id=og.group_id WHERE og.offer_id=? ORDER BY g.id', (r['id'],))],
            'rates': [{'percent': x['percent'], 'delivery': x['delivery']} for x in conn.execute('SELECT percent,delivery FROM offer_rates WHERE offer_id=? ORDER BY position', (r['id'],))],
            'request_type': r['request_type'], 'vat': r['vat'], 'min_amount': r['min_amount'], 'payment_terms': r['payment_terms'], 'color': r['color'], 'status': r['status'],
            'source_ref': r['source_ref'], 'raw_text': r['raw_text'], 'note': r['note'], 'supersedes_uid': r['supersedes_uid'],
            'checked_at': r['checked_at'], 'created_at': r['created_at'], 'updated_at': r['updated_at'],
            'days': [d[0] for d in conn.execute('SELECT day FROM offer_days WHERE offer_id=? ORDER BY day', (r['id'],))],
            'files': [{'uid': f['uid'], 'name': f['name'], 'mime': f['mime'], 'size': f['size'], 'sha256': f['sha256'], 'path': f['rel_path'], 'created_at': f['created_at']}
                      for f in conn.execute('SELECT * FROM offer_files WHERE offer_id=? AND removed_at IS NULL ORDER BY id', (r['id'],))]})
    return {'format': EXPORT_FORMAT, 'version': EXPORT_VERSION, 'exported_at': now(), 'chats': chats, 'companies': companies, 'groups': groups, 'offers': offers}


def import_all(conn, data, dry_run=True):
    """Загружает файл экспорта. Совпадения находятся по uid, затем по естественному ключу; существующее не перезаписывается."""
    if not isinstance(data, dict) or data.get('format') != EXPORT_FORMAT or data.get('version') != EXPORT_VERSION:
        raise ValidationError(f'Нужен файл формата {EXPORT_FORMAT} версии {EXPORT_VERSION}')
    for key in ('chats', 'companies', 'groups', 'offers'):
        if not isinstance(data.get(key), list):
            raise ValidationError(f'В файле нет списка «{key}»')
    report = {'dry_run': dry_run, 'created': {}, 'existing': {}, 'skipped': []}
    context = transaction(conn)
    with context:
        maps = {'chats': {}, 'companies': {}, 'groups': {}}
        for kind, table, finder in (
            ('chats', 'chats', lambda i: conn.execute('SELECT id FROM chats WHERE uid=? OR name_norm=?', (i.get('uid'), norm(i.get('name')))).fetchone()),
            ('companies', 'companies', lambda i: conn.execute('SELECT id FROM companies WHERE uid=? OR (name_norm=? AND inn=?)', (i.get('uid'), norm(i.get('name')), i.get('inn') or '')).fetchone()),
            ('groups', 'groups', lambda i: conn.execute('SELECT id FROM groups WHERE uid=? OR name_norm=?', (i.get('uid'), norm(i.get('name')))).fetchone()),
        ):
            created = existing = 0
            for item in data[kind]:
                if not isinstance(item, dict) or not isinstance(item.get('uid'), str) or not item.get('uid') or not isinstance(item.get('name'), str) or not item.get('name'):
                    raise ValidationError(f'«{kind}»: у каждой записи нужны uid и name')
                found = finder(item)
                if found:
                    maps[kind][item['uid']] = found['id']
                    existing += 1
                    continue
                if kind == 'chats':
                    new_id = conn.execute('INSERT INTO chats(uid,name,name_norm,platform,note,archived,created_at) VALUES (?,?,?,?,?,?,?)',
                                          (item['uid'], item['name'], norm(item['name']), item.get('platform') if item.get('platform') in PLATFORMS else 'other',
                                           item.get('note') or '', 1 if item.get('archived') else 0, item.get('created_at') or now())).lastrowid
                elif kind == 'companies':
                    new_id = conn.execute('INSERT INTO companies(uid,name,name_norm,inn,note,created_at) VALUES (?,?,?,?,?,?)',
                                          (item['uid'], item['name'], norm(item['name']), _inn(item.get('inn')), item.get('note') or '', item.get('created_at') or now())).lastrowid
                else:
                    new_id = conn.execute('INSERT INTO groups(uid,name,name_norm,builtin,created_at) VALUES (?,?,?,?,?)',
                                          (item['uid'], item['name'], norm(item['name']), 1 if item.get('builtin') else 0, item.get('created_at') or now())).lastrowid
                    for alias in item.get('aliases') or []:
                        conn.execute('INSERT OR IGNORE INTO group_aliases(group_id,alias,alias_norm) VALUES (?,?,?)', (new_id, alias, norm(alias)))
                maps[kind][item['uid']] = new_id
                created += 1
            report['created'][kind], report['existing'][kind] = created, existing
        created = existing = 0
        pending = []
        for item in data['offers']:
            if not isinstance(item, dict) or not item.get('uid'):
                raise ValidationError('«offers»: у каждой записи нужен uid')
            if conn.execute('SELECT 1 FROM offers WHERE uid=?', (item['uid'],)).fetchone():
                existing += 1
                continue
            if item.get('chat_uid') not in maps['chats'] or item.get('company_uid') not in maps['companies']:
                report['skipped'].append({'uid': item['uid'], 'reason': 'нет чата или компании в файле'})
                continue
            payload = {k: item.get(k) for k in ('date', 'request_type', 'vat', 'min_amount', 'payment_terms', 'color', 'status', 'source_ref', 'raw_text', 'note')}
            payload.update(chat_id=maps['chats'][item['chat_uid']], company_id=maps['companies'][item['company_uid']],
                           groups=[maps['groups'][g] for g in item.get('group_uids') or [] if g in maps['groups']], rates=item.get('rates') or [])
            data_clean = clean_offer(conn, {k: v for k, v in payload.items() if v is not None}, lenient_vat=True)
            offer_id = conn.execute(
                'INSERT INTO offers(uid,chat_id,company_id,date,request_type,vat,min_amount,payment_terms,color,status,source_ref,raw_text,note,checked_at,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (item['uid'], data_clean['chat_id'], data_clean['company_id'], data_clean['date'], data_clean['request_type'], data_clean['vat'], data_clean['min_amount'], data_clean['payment_terms'],
                 data_clean['color'], data_clean['status'], data_clean['source_ref'], data_clean['raw_text'], data_clean['note'], item.get('checked_at'),
                 item.get('created_at') or now(), item.get('updated_at') or now())).lastrowid
            _write_children(conn, offer_id, data_clean)
            conn.execute('UPDATE offers SET search_text=? WHERE id=?', (_search_text(conn, offer_id), offer_id))
            # Список дней в файле главнее даты предложения, даже пустой: карточку, убранную из дней, не возвращаем в день её даты.
            for day in (item['days'] if isinstance(item.get('days'), list) else [data_clean['date']]):
                conn.execute('INSERT OR IGNORE INTO offer_days(offer_id,day,marked_at) VALUES (?,?,?)', (offer_id, _day(day), now()))
            if item.get('supersedes_uid'):
                pending.append((offer_id, item['supersedes_uid']))
            created += 1
        for offer_id, uid in pending:
            row = conn.execute('SELECT id FROM offers WHERE uid=?', (uid,)).fetchone()
            if row:
                conn.execute('UPDATE offers SET supersedes_id=? WHERE id=?', (row['id'], offer_id))
        report['created']['offers'], report['existing']['offers'] = created, existing
        reindex(conn)
        if dry_run:
            conn.execute('ROLLBACK')
            conn.execute('BEGIN IMMEDIATE')  # завершается обычным COMMIT контекста
        else:
            audit(conn, 'import', None, 'import', {'created': report['created'], 'skipped': len(report['skipped'])})
    return report


def stats(conn):
    return {
        'schema_version': conn.execute('PRAGMA user_version').fetchone()[0],
        'chats': conn.execute('SELECT COUNT(*) FROM chats').fetchone()[0],
        'companies': conn.execute('SELECT COUNT(*) FROM companies').fetchone()[0],
        'groups': conn.execute('SELECT COUNT(*) FROM groups').fetchone()[0],
        'offers': conn.execute('SELECT COUNT(*) FROM offers').fetchone()[0],
    }


def backup_to(conn, destination):
    """Согласованная копия базы средствами SQLite (безопасна при работающем сервере)."""
    target = sqlite3.connect(str(destination))
    try:
        conn.backup(target)
    finally:
        target.close()
