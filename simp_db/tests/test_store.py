"""Хранилище: миграция первой версии, справочник групп, поиск, версии предложений, экспорт и импорт."""
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import store  # noqa: E402

CATALOG, SEED = ROOT / 'catalog.json', ROOT / 'seed.json'


def make_db(seed=True):
    folder = tempfile.TemporaryDirectory()
    path = Path(folder.name) / 'market.db'
    report = store.init_db(path, CATALOG, SEED if seed else None)
    return folder, path, report


def offer(chat='Чат А', company='ООО Ромашка', **extra):
    return {'date': '2026-11-23', 'chat_name': chat, 'company_name': company, **extra}


class SeedAndMigration(unittest.TestCase):
    def test_empty_database_is_seeded_without_losing_records(self):
        folder, path, report = make_db()
        self.addCleanup(folder.cleanup)
        conn = store.connect(path)
        seed = json.loads(SEED.read_text(encoding='utf-8'))
        self.assertEqual(report['seeded'], len(seed))
        self.assertEqual(store.stats(conn)['offers'], len(seed))
        # Исходные формулировки ставок и текст сохранены дословно, ИНН не придуманы.
        first = next(x for x in seed if x['id'] == 19)
        item = store.list_offers(conn, {'q': 'СТРОЙ-ПОТЕНЦИАЛ'})['items'][0]
        self.assertEqual(item['company']['inn'], first['inn'])
        self.assertEqual([(r['percent'], r['delivery']) for r in item['rates']], [(r['percent'], r['delivery']) for r in first['rates']])
        self.assertEqual(item['color'], 'green')
        self.assertTrue(all(o['company']['inn'] == '' for o in store.list_offers(conn, {'limit': 1000})['items'] if o['company']['name'] == 'ООО «ТСК»'))
        # Повторный запуск ничего не дублирует.
        self.assertEqual(store.init_db(path, CATALOG, SEED)['seeded'], 0)
        self.assertEqual(store.stats(conn)['offers'], len(seed))

    def test_legacy_database_is_migrated_with_backup(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / 'market.db'
        legacy = sqlite3.connect(path)
        legacy.execute('CREATE TABLE offers (id INTEGER PRIMARY KEY, payload TEXT NOT NULL)')
        rows = [{'channel': 'Старый канал', 'company': 'ООО Старая', 'inn': '7705926523', 'date': '2026-11-01', 'status': 'yellow', 'groups': ['Металлопрокат', 'Редкий товар'],
                 'rates': [{'percent': 12, 'delivery': 'день в день'}], 'raw': '12% день в день', 'vat': '22%', 'payment': 'от 1 млн'}]
        for row in rows:
            legacy.execute('INSERT INTO offers(payload) VALUES (?)', (json.dumps(row, ensure_ascii=False),))
        legacy.commit()
        legacy.close()
        report = store.init_db(path, CATALOG, SEED)
        self.assertEqual((report['migrated_legacy'], report['seeded']), (1, 0))
        self.assertTrue(Path(report['backup']).exists())
        self.assertEqual(report['unmapped_groups'], ['Редкий товар'])
        conn = store.connect(path)
        item = store.list_offers(conn, {})['items'][0]
        self.assertEqual((item['chat']['name'], item['color'], item['status'], item['payment_terms']), ('Старый канал', 'yellow', 'check', 'от 1 млн'))
        # «Металлопрокат» — явный синоним группы справочника; «Редкий товар» остаётся отдельной группой.
        self.assertEqual(sorted(g['name'] for g in item['groups']), ['Металлы и металлолом', 'Редкий товар'])
        self.assertEqual(conn.execute('SELECT COUNT(*) FROM legacy_offers').fetchone()[0], 1)


class SearchAndGroups(unittest.TestCase):
    def setUp(self):
        folder, self.path, _ = make_db(seed=False)
        self.addCleanup(folder.cleanup)
        self.conn = store.connect(self.path)

    def test_search_finds_company_by_work_through_group_synonym(self):
        a = store.save_offer(self.conn, offer(company='ООО Строй', groups=['Работы и прочие услуги'], raw_text='принимаем оплаты'))
        store.save_offer(self.conn, offer(company='ООО Металл', groups=['Металлы и металлолом']))
        found = store.list_offers(self.conn, {'q': 'строительные работы'})
        self.assertEqual([o['id'] for o in found['items']], [a['id']])
        self.assertIn('группа «Работы и прочие услуги» (синоним «строительные работы»)', found['items'][0]['match'][0])
        # Разговорная форма запроса: падежи и служебные слова не мешают.
        self.assertEqual([o['id'] for o in store.list_offers(self.conn, {'q': 'организацию найти со строительными работами'})['items']], [a['id']])
        # Слова запроса складываются по «и»; регистр и «ё» не важны.
        self.assertEqual(store.list_offers(self.conn, {'q': 'СТРОЙ принимаем'})['total'], 1)
        self.assertEqual(store.list_offers(self.conn, {'q': 'строй металл'})['total'], 0)

    def test_filters_work_together(self):
        store.save_offer(self.conn, offer(chat='А', company='Первая', color='green', date='2026-11-20', rates=[{'percent': 18, 'delivery': 'через день'}], groups=['Запчасти и шины']))
        store.save_offer(self.conn, offer(chat='Б', company='Вторая', color='green', date='2026-11-22', rates=[{'percent': 25, 'delivery': ''}], groups=['Запчасти и шины']))
        store.save_offer(self.conn, offer(chat='А', company='Третья', color='red', date='2026-11-22', rates=[{'percent': 19, 'delivery': ''}]))
        chats = {c['name']: c['id'] for c in store.list_chats(self.conn)}
        group = next(g['id'] for g in store.list_groups(self.conn) if g['name'] == 'Запчасти и шины')
        names = lambda f: sorted(o['company']['name'] for o in store.list_offers(self.conn, f)['items'])
        self.assertEqual(names({'chat_id': chats['А'], 'color': 'green', 'group_id': group}), ['Первая'])
        self.assertEqual(names({'date_from': '2026-11-21', 'rate_min': '19', 'rate_max': '20'}), ['Третья'])
        self.assertEqual(names({'rate_min': '18,5'}), ['Вторая', 'Третья'])
        self.assertEqual(names({'q': 'вторая', 'date_to': '2026-11-21'}), [])

    def test_inn_is_checked_and_never_guessed(self):
        with self.assertRaises(store.ValidationError):
            store.save_offer(self.conn, offer(inn='123'))
        saved = store.save_offer(self.conn, offer(inn='7705926523'))
        self.assertEqual(saved['company']['inn'], '7705926523')
        self.assertEqual(store.save_offer(self.conn, offer(company='Без ИНН'))['company']['inn'], '')

    def test_groups_can_be_renamed_extended_and_merged(self):
        custom = store.save_group(self.conn, {'name': 'Лес', 'aliases': ['древесина']})
        own = store.save_offer(self.conn, offer(groups=[custom['id']]))
        self.assertEqual(store.list_offers(self.conn, {'q': 'древесина'})['total'], 1)
        target = next(g for g in store.list_groups(self.conn) if g['name'].startswith('Стройматериалы'))
        merged = store.merge_groups(self.conn, custom['id'], target['id'])
        self.assertIn('Лес', merged['aliases'])
        self.assertEqual([g['name'] for g in store.offer_detail(self.conn, own['id'])['groups']], [target['name']])
        self.assertEqual(store.list_offers(self.conn, {'q': 'древесина'})['total'], 1)  # синонимы переехали вместе с группой
        self.assertEqual(store.list_offers(self.conn, {'q': 'лес'})['total'], 1)
        with self.assertRaises(store.Conflict):
            store.save_group(self.conn, {'name': 'мебель и товары для дома'})

    def test_chats_are_unique_and_archived_not_deleted(self):
        chat = store.save_chat(self.conn, {'name': 'Новый чат', 'platform': 'whatsapp'})
        with self.assertRaises(store.Conflict):
            store.save_chat(self.conn, {'name': 'новый  ЧАТ'})
        self.assertEqual(store.save_chat(self.conn, {'archived': True}, chat['id'])['archived'], True)
        with self.assertRaises(store.ValidationError):
            store.save_chat(self.conn, {'name': 'X', 'platform': 'viber'})


class CardText(unittest.TestCase):
    def setUp(self):
        folder, self.path, _ = make_db(seed=False)
        self.addCleanup(folder.cleanup)
        self.conn = store.connect(self.path)

    def test_client_text_matches_the_sent_card_and_leaves_out_service_data(self):
        saved = store.save_offer(self.conn, offer(
            company='ООО СТРОЙ-ПОТЕНЦИАЛ', inn='7705926523', vat='НДС 22%', color='green', min_amount='от 1 млн',
            payment_terms='Прием оплат от 1 млн от зеленых и желтых без типологий',
            groups=['Металлы и металлолом', 'Стройматериалы и древесные материалы'],
            rates=[{'percent': 18, 'delivery': 'отгрузка через день'}, {'percent': 19, 'delivery': 'день в день'}],
            raw_text='18% через день', note='проверить', source_ref='23.11!B10'))
        self.assertEqual(saved['client_text'], '\n'.join([
            'ООО СТРОЙ-ПОТЕНЦИАЛ — ИНН 7705926523', 'НДС: 22%',
            'Вариант 1: цена 18% · выдача: отгрузка через день', 'Вариант 2: цена 19% · выдача: день в день',
            'Назначение: Металлы и металлолом; Стройматериалы и древесные материалы', 'Минимальная сумма: от 1 млн',
            'Приём оплат: Прием оплат от 1 млн от зеленых и желтых без типологий', 'Светофор: 🟢 зелёный']))
        for service in ('Чат А', '23.11!B10', '18% через день', 'проверить'):
            self.assertNotIn(service, saved['client_text'])
            self.assertIn(service, saved['full_text'])
        self.assertTrue(saved['full_text'].startswith(saved['client_text']))

    def test_unknown_values_are_not_invented(self):
        saved = store.save_offer(self.conn, offer(company='ООО Пусто'))
        self.assertEqual(saved['client_text'], 'ООО Пусто — ИНН не указан\nНДС: не указан\nЦена: на согласовании\nСветофор: не указан')
        one = store.save_offer(self.conn, offer(company='ООО Одна', rates=[{'percent': 7.5, 'delivery': ''}, ]))
        self.assertEqual(one['client_text'].splitlines()[2], 'Цена: 7.5%')
        text_only = store.save_offer(self.conn, offer(company='ООО Текст', rates=[{'percent': None, 'delivery': 'по согласованию'}]))
        self.assertEqual(text_only['client_text'].splitlines()[2:4], ['Цена: на согласовании', 'Выдача: по согласованию'])


class DryRun(unittest.TestCase):
    def test_dry_run_validates_and_previews_without_writing_anything(self):
        folder, path, _ = make_db(seed=False)
        self.addCleanup(folder.cleanup)
        conn = store.connect(path)
        before = store.stats(conn)
        preview = store.save_offer(conn, offer(chat='Новый чат', company='ООО Новая', inn='7705926523', vat='22%', groups=['Придуманная группа'],
                                               rates=[{'percent': 18, 'delivery': 'через день'}]), dry_run=True)
        self.assertEqual((preview['id'], preview['uid'], preview['dry_run']), (None, None, True))
        self.assertEqual(preview['client_text'].splitlines()[:3], ['ООО Новая — ИНН 7705926523', 'НДС: 22%', 'Цена: 18%'])
        self.assertEqual(store.stats(conn), before)  # не созданы ни предложение, ни чат, ни компания, ни группа
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM audit_log WHERE entity='offer'").fetchone()[0], 0)
        with self.assertRaises(store.ValidationError):
            store.save_offer(conn, offer(vat='4,5% НДС'), dry_run=True)
        # Обычное сохранение после пробного работает.
        self.assertIsNotNone(store.save_offer(conn, offer(chat='Новый чат', company='ООО Новая'))['id'])


class Vat(unittest.TestCase):
    def setUp(self):
        folder, self.path, _ = make_db(seed=False)
        self.addCleanup(folder.cleanup)
        self.conn = store.connect(self.path)

    def test_normalize_follows_the_main_system_list(self):
        for raw, expected in (('22%', 'НДС 22%'), ('с НДС 22', 'НДС 22%'), ('НДС22%', 'НДС 22%'), ('ндс 7', 'НДС 7%'), ('без ндс', 'Без НДС'),
                              ('безотчет', 'Безотчёт'), ('0%', 'НДС 0%'), ('', ''), ('не указан', '')):
            self.assertEqual(store.normalize_vat(raw), expected, raw)
        for raw in ('4,5% НДС', 'НДС 4,5%', '18%', 'какой-то'):
            self.assertIsNone(store.normalize_vat(raw), raw)

    def test_only_listed_values_are_saved_but_old_text_is_not_lost(self):
        self.assertEqual(store.save_offer(self.conn, offer(vat='22%'))['vat'], 'НДС 22%')
        with self.assertRaises(store.ValidationError) as caught:
            store.save_offer(self.conn, offer(vat='4,5% НДС'))
        self.assertIn('НДС 22%', str(caught.exception))
        legacy = store.save_offer(self.conn, offer(company='Старая'), lenient_vat=True)
        self.conn.execute('UPDATE offers SET vat=? WHERE id=?', ('4,5% НДС (пп от 8 млн)', legacy['id']))
        # Правка других полей не стирает нестандартное значение, пока его не заменят.
        kept = store.save_offer(self.conn, {'note': 'уточнено'}, offer_id=legacy['id'])
        self.assertEqual(kept['vat'], '4,5% НДС (пп от 8 млн)')
        self.assertEqual(store.save_offer(self.conn, {'vat': 'Безотчёт'}, offer_id=legacy['id'])['vat'], 'Безотчёт')

    def test_migration_from_schema_2_normalizes_exact_matches_only(self):
        store.save_offer(self.conn, offer(company='А'), lenient_vat=True)
        store.save_offer(self.conn, offer(company='Б'), lenient_vat=True)
        self.conn.execute("UPDATE offers SET vat='22%' WHERE company_id=(SELECT id FROM companies WHERE name='А')")
        self.conn.execute("UPDATE offers SET vat='4,5% НДС' WHERE company_id=(SELECT id FROM companies WHERE name='Б')")
        self.conn.execute('DROP TABLE offer_files')
        self.conn.execute('PRAGMA user_version=2')
        self.conn.close()
        report = store.init_db(self.path, CATALOG, None)
        self.assertEqual(report['vat_normalized'], 1)
        self.assertTrue(self.path.with_name(self.path.name + '.before-v3.bak').exists())
        self.assertTrue(self.path.with_name(self.path.name + '.before-v4.bak').exists())
        conn = store.connect(self.path)
        values = {o['company']['name']: o['vat'] for o in store.list_offers(conn, {})['items']}
        self.assertEqual(values, {'А': 'НДС 22%', 'Б': '4,5% НДС'})
        self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], store.SCHEMA_VERSION)
        self.assertEqual(conn.execute('SELECT COUNT(*) FROM offer_files').fetchone()[0], 0)


class WorkingDays(unittest.TestCase):
    def setUp(self):
        folder, self.path, _ = make_db(seed=False)
        self.addCleanup(folder.cleanup)
        self.conn = store.connect(self.path)

    def ids(self, **filters):
        return sorted(o['company']['name'] for o in store.list_offers(self.conn, filters)['items'])

    def test_offer_is_actual_on_its_own_day_and_can_be_marked_for_others(self):
        saved = store.save_offer(self.conn, offer(company='ООО Вчера', date='2026-11-22'))
        self.assertEqual(saved['days'], ['2026-11-22'])
        self.assertEqual(self.ids(day='2026-11-23', scope='in'), [])
        self.assertEqual(self.ids(day='2026-11-23', scope='out'), ['ООО Вчера'])
        # Одна кнопка: «актуально в этом дне». Повтор безопасен, отметку можно снять.
        marked = store.set_offer_day(self.conn, saved['id'], '2026-11-23')
        self.assertEqual(marked['days'], ['2026-11-23', '2026-11-22'])
        store.set_offer_day(self.conn, saved['id'], '2026-11-23')
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM audit_log WHERE action='day_add'").fetchone()[0], 1)
        self.assertEqual(self.ids(day='2026-11-23', scope='in'), ['ООО Вчера'])
        self.assertEqual(self.ids(day='2026-11-22', scope='in'), ['ООО Вчера'])  # вчерашний день не потерян
        store.set_offer_day(self.conn, saved['id'], '2026-11-23', active=False)
        self.assertEqual(self.ids(day='2026-11-23', scope='in'), [])
        with self.assertRaises(store.ValidationError):
            store.set_offer_day(self.conn, saved['id'], '23.11')
        with self.assertRaises(store.NotFound):
            store.set_offer_day(self.conn, 999, '2026-11-23')

    def test_new_version_replaces_the_old_one_for_that_day_only(self):
        first = store.save_offer(self.conn, offer(company='ООО Версии', date='2026-11-22', rates=[{'percent': 18, 'delivery': ''}]))
        store.set_offer_day(self.conn, first['id'], '2026-11-23')
        second = store.save_offer(self.conn, offer(company='ООО Версии', date='2026-11-23', rates=[{'percent': 17, 'delivery': ''}]), supersedes_id=first['id'])
        self.assertEqual(store.offer_detail(self.conn, first['id'])['days'], ['2026-11-22'])
        self.assertEqual(second['days'], ['2026-11-23'])
        self.assertEqual([o['rates'][0]['percent'] for o in store.list_offers(self.conn, {'day': '2026-11-23', 'scope': 'in'})['items']], [17])

    def test_carry_moves_actual_cards_to_another_day_without_archived_ones(self):
        a = store.save_offer(self.conn, offer(company='А', date='2026-11-22'))
        b = store.save_offer(self.conn, offer(company='Б', date='2026-11-22'))
        store.save_offer(self.conn, offer(company='В', date='2026-11-22', status='archive'))
        store.set_offer_day(self.conn, b['id'], '2026-11-23')  # уже отмечена
        preview = store.carry_day(self.conn, '2026-11-22', '2026-11-23', dry_run=True)
        self.assertEqual((preview['count'], preview['dry_run']), (1, True))
        self.assertEqual(self.ids(day='2026-11-23', scope='in'), ['Б'])
        done = store.carry_day(self.conn, '2026-11-22', '2026-11-23', dry_run=False)
        self.assertEqual(done['count'], 1)
        self.assertEqual(self.ids(day='2026-11-23', scope='in'), ['А', 'Б'])
        self.assertEqual(store.carry_day(self.conn, '2026-11-22', '2026-11-23', dry_run=False)['count'], 0)
        self.assertEqual(store.list_days(self.conn)[:2], [{'day': '2026-11-23', 'offers': 2}, {'day': '2026-11-22', 'offers': 2}])
        with self.assertRaises(store.ValidationError):
            store.carry_day(self.conn, '2026-11-22', '2026-11-22')

    def test_transfer_from_an_old_day_moves_selected_cards_and_can_be_undone(self):
        a = store.save_offer(self.conn, offer(company='А', date='2026-11-22'))
        b = store.save_offer(self.conn, offer(company='Б', date='2026-11-22'))
        store.save_offer(self.conn, offer(company='В', date='2026-11-23'))
        # Список переноса: актуальны в старом дне и ещё не в новом.
        pending = lambda: self.ids(day='2026-11-22', scope='in', not_day='2026-11-23')
        self.assertEqual(pending(), ['А', 'Б'])
        moved = store.mark_days(self.conn, [a['id']], '2026-11-23')
        self.assertEqual((moved['count'], moved['active']), (1, True))
        self.assertEqual(pending(), ['Б'])  # перенесённая карточка уходит из списка «ещё не перенесено»
        self.assertEqual(self.ids(day='2026-11-22', scope='in'), ['А', 'Б'])  # а в старом дне остаётся
        self.assertEqual(self.ids(day='2026-11-23', scope='in'), ['А', 'В'])
        self.assertEqual(store.mark_days(self.conn, [a['id'], b['id']], '2026-11-23')['count'], 1)  # уже отмеченные не считаются
        self.assertEqual(store.mark_days(self.conn, [a['id'], b['id']], '2026-11-23', active=False)['count'], 2)  # отмена переноса
        self.assertEqual(pending(), ['А', 'Б'])
        for bad in ([], [True], ['1'], None):
            with self.assertRaises(store.ValidationError):
                store.mark_days(self.conn, bad, '2026-11-23')
        with self.assertRaises(store.NotFound):
            store.mark_days(self.conn, [a['id'], 9999], '2026-11-23')

    def test_days_survive_export_and_import_and_migration(self):
        saved = store.save_offer(self.conn, offer(company='ООО Дни', date='2026-11-22'))
        store.set_offer_day(self.conn, saved['id'], '2026-11-24')
        data = store.export_all(self.conn)
        self.assertEqual(data['offers'][0]['days'], ['2026-11-22', '2026-11-24'])
        folder, other_path, _ = make_db(seed=False)
        self.addCleanup(folder.cleanup)
        target = store.connect(other_path)
        store.import_all(target, data, dry_run=False)
        self.assertEqual(store.list_offers(target, {})['items'][0]['days'], ['2026-11-24', '2026-11-22'])
        # Карточка без отмеченных дней остаётся без дней, а файл без поля days даёт день по дате.
        loose = store.save_offer(self.conn, offer(company='ООО Без дней', date='2026-11-22'))
        self.conn.execute('DELETE FROM offer_days WHERE offer_id=?', (loose['id'],))
        data = store.export_all(self.conn)
        folder2, third_path, _ = make_db(seed=False)
        self.addCleanup(folder2.cleanup)
        third = store.connect(third_path)
        store.import_all(third, data, dry_run=False)
        self.assertEqual({o['company']['name']: o['days'] for o in store.list_offers(third, {})['items']}['ООО Без дней'], [])
        for item in data['offers']:
            item.pop('days')
        folder3, fourth_path, _ = make_db(seed=False)
        self.addCleanup(folder3.cleanup)
        fourth = store.connect(fourth_path)
        store.import_all(fourth, data, dry_run=False)
        self.assertEqual({o['company']['name']: o['days'] for o in store.list_offers(fourth, {})['items']}['ООО Без дней'], ['2026-11-22'])
        # База схемы 3 получает дни из дат предложений.
        self.conn.execute('DROP TABLE offer_days')
        self.conn.execute('PRAGMA user_version=3')
        self.conn.close()
        store.init_db(self.path, CATALOG, None)
        conn = store.connect(self.path)
        self.assertEqual(store.list_offers(conn, {})['items'][0]['days'], ['2026-11-22'])


class Hardening(unittest.TestCase):
    def setUp(self):
        folder, self.path, _ = make_db(seed=False)
        self.addCleanup(folder.cleanup)
        self.conn = store.connect(self.path)

    def test_wrong_types_are_validation_errors_not_crashes(self):
        for filters in ({'chat_id': 'abc'}, {'group_id': 'x'}, {'company_id': [1]}, {'limit': 'много'}):
            with self.assertRaises(store.ValidationError, msg=filters):
                store.list_offers(self.conn, filters)
        saved = store.save_offer(self.conn, offer())
        for body in (['x'], 'текст', None):
            with self.assertRaises(store.ValidationError):
                store.save_offer(self.conn, body, offer_id=saved['id'])
            with self.assertRaises(store.ValidationError):
                store.save_company(self.conn, body, saved['company']['id'])
        for bad in ({'chat_id': [1]}, {'company_id': {'a': 1}}, {'chat_id': 10 ** 30}):
            with self.assertRaises(store.ValidationError, msg=bad):
                store.save_offer(self.conn, {**offer(), **bad})
        with self.assertRaises(store.ValidationError):
            store.save_offer(self.conn, offer(), supersedes_id=[1])
        with self.assertRaises(store.ValidationError):
            store.mark_days(self.conn, [10 ** 30], '2026-11-23')
        with self.assertRaises(store.ValidationError):
            store.import_all(self.conn, {'format': store.EXPORT_FORMAT, 'version': 1, 'chats': [{'uid': 'a', 'name': ['x']}], 'companies': [], 'groups': [], 'offers': []})

    def test_fixing_the_date_moves_the_day_that_came_with_it(self):
        saved = store.save_offer(self.conn, offer(date='2026-11-23'))
        store.set_offer_day(self.conn, saved['id'], '2026-11-26')
        moved = store.save_offer(self.conn, {'date': '2026-11-24'}, offer_id=saved['id'])
        self.assertEqual(moved['days'], ['2026-11-26', '2026-11-24'])  # день по прежней дате переехал, ручная отметка осталась

    def test_percent_and_underscore_in_a_query_are_plain_characters(self):
        store.save_offer(self.conn, offer(groups=['Запчасти и шины']))
        self.assertEqual(store.list_offers(self.conn, {'q': '_'})['total'], 0)
        self.assertEqual(store.list_offers(self.conn, {'q': 'запчасти'})['total'], 1)

    def test_large_selections_do_not_exceed_sqlite_parameter_limit(self):
        for number in range(450):
            store.save_offer(self.conn, offer(company=f'ООО Номер {number}'))
        page = store.list_offers(self.conn, {'limit': 1000})
        self.assertEqual((len(page['items']), page['total']), (450, 450))
        ids = [o['id'] for o in page['items']]
        self.assertEqual(store.mark_days(self.conn, ids, '2026-11-30')['count'], 450)

    def test_foreign_or_broken_files_are_refused_and_backups_are_kept(self):
        import sqlite3
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        foreign = Path(folder.name) / 'other.db'
        other = sqlite3.connect(foreign)
        other.execute('CREATE TABLE notes (id INTEGER)')
        other.commit()
        other.close()
        with self.assertRaises(RuntimeError):
            store.init_db(foreign, CATALOG, None)
        self.assertEqual(sqlite3.connect(foreign).execute("SELECT name FROM sqlite_master").fetchall(), [('notes',)])  # чужая база не тронута
        garbage = Path(folder.name) / 'garbage.db'
        garbage.write_bytes(b'not a database at all' * 50)
        with self.assertRaises(sqlite3.DatabaseError):
            store.init_db(garbage, CATALOG, None)
        # Копия перед миграцией не затирает уже существующую.
        self.conn.execute('PRAGMA user_version=3')
        self.conn.close()
        first = self.path.with_name(self.path.name + '.before-v4.bak')
        first.write_bytes(b'old copy')
        store.init_db(self.path, CATALOG, None)
        self.assertEqual(first.read_bytes(), b'old copy')
        self.assertEqual(len(list(self.path.parent.glob('market.db.before-v4*.bak'))), 2)


class Versions(unittest.TestCase):
    def setUp(self):
        folder, self.path, _ = make_db(seed=False)
        self.addCleanup(folder.cleanup)
        self.conn = store.connect(self.path)

    def test_repeat_creates_new_record_and_keeps_history(self):
        first = store.save_offer(self.conn, offer(rates=[{'percent': 18, 'delivery': 'через день'}]))
        second = store.save_offer(self.conn, {**offer(date='2026-11-24', rates=[{'percent': 17, 'delivery': 'через день'}])}, supersedes_id=first['id'])
        self.assertEqual(second['supersedes_id'], first['id'])
        self.assertEqual(store.list_offers(self.conn, {})['total'], 2)
        self.assertEqual([h['id'] for h in store.offer_detail(self.conn, second['id'])['history']], [first['id']])
        self.assertEqual(store.offer_detail(self.conn, first['id'])['rates'][0]['percent'], 18)

    def test_edit_is_audited_and_archive_hides_without_deleting(self):
        saved = store.save_offer(self.conn, offer(note='было'))
        store.save_offer(self.conn, {'note': 'стало', 'status': 'actual'}, offer_id=saved['id'])
        row = self.conn.execute("SELECT data FROM audit_log WHERE entity='offer' AND action='update'").fetchone()
        self.assertEqual(json.loads(row[0])['before']['note'], 'было')
        self.assertIsNotNone(store.offer_detail(self.conn, saved['id'])['checked_at'])
        store.save_offer(self.conn, {'status': 'archive'}, offer_id=saved['id'])
        self.assertEqual(store.list_offers(self.conn, {})['total'], 0)
        self.assertEqual(store.list_offers(self.conn, {'include_archived': '1'})['total'], 1)
        self.assertEqual(store.list_offers(self.conn, {'status': 'archive'})['total'], 1)

    def test_rates_accept_text_percent_and_reject_garbage(self):
        saved = store.save_offer(self.conn, offer(rates=[{'percent': '7,5%', 'delivery': ''}, {'percent': '', 'delivery': 'по согласованию'}, {'percent': '', 'delivery': ''}]))
        self.assertEqual([(r['percent'], r['delivery']) for r in saved['rates']], [(7.5, ''), (None, 'по согласованию')])
        with self.assertRaises(store.ValidationError):
            store.save_offer(self.conn, offer(rates=[{'percent': 'много', 'delivery': ''}]))


class RequestType(unittest.TestCase):
    def setUp(self):
        folder, self.path, _ = make_db(seed=False)
        self.addCleanup(folder.cleanup)
        self.conn = store.connect(self.path)

    def test_default_is_receive_payment_and_the_field_is_optional(self):
        saved = store.save_offer(self.conn, offer(company='ООО Тип'))
        self.assertEqual(saved['request_type'], 'receive_payment')
        # Пустое значение — тоже значение по умолчанию; правка других полей тип не меняет.
        self.assertEqual(store.save_offer(self.conn, offer(company='ООО Пусто', request_type=''))['request_type'], 'receive_payment')
        sent = store.save_offer(self.conn, offer(company='ООО Отправка', request_type='send_payment'))
        self.assertEqual(sent['request_type'], 'send_payment')
        edited = store.save_offer(self.conn, {'note': 'проверить'}, offer_id=sent['id'])
        self.assertEqual(edited['request_type'], 'send_payment')
        changed = store.save_offer(self.conn, {'request_type': 'receive_payment'}, offer_id=sent['id'])
        self.assertEqual(changed['request_type'], 'receive_payment')
        for wrong in ('pay', 5, ['send_payment'], 'Получить оплату'):
            with self.assertRaises(store.ValidationError):
                store.save_offer(self.conn, offer(company='ООО Плохой', request_type=wrong))

    def test_type_is_internal_and_never_reaches_the_text_for_recipients(self):
        for kind, label in (('receive_payment', 'Получить оплату'), ('send_payment', 'Отправить оплату')):
            saved = store.save_offer(self.conn, offer(company='ООО Рассылка ' + str(len(kind)), request_type=kind, vat='НДС 22%', color='green'))
            for text in (saved['client_text'], saved['full_text']):
                for word in (label, kind, 'Тип запроса', 'оплату'):
                    self.assertNotIn(word, text)
        # Тип не меняет текст: две карточки с разными типами дают одинаковый текст, кроме названия компании.
        a = store.save_offer(self.conn, offer(company='ООО Одинаково', request_type='receive_payment', vat='НДС 20%'))
        b = store.save_offer(self.conn, offer(company='ООО Одинаково', request_type='send_payment', vat='НДС 20%'))
        self.assertEqual(a['client_text'], b['client_text'])

    def test_filter_audit_and_repeat(self):
        a = store.save_offer(self.conn, offer(company='ООО Получить'))
        b = store.save_offer(self.conn, offer(company='ООО Отправить', request_type='send_payment'))
        names = lambda filters: [o['company']['name'] for o in store.list_offers(self.conn, filters)['items']]
        self.assertEqual(names({'request_type': 'send_payment'}), ['ООО Отправить'])
        self.assertEqual(names({'request_type': 'receive_payment'}), ['ООО Получить'])
        self.assertEqual(len(names({})), 2)
        with self.assertRaises(store.ValidationError):
            store.list_offers(self.conn, {'request_type': 'другое'})
        store.save_offer(self.conn, {'request_type': 'receive_payment'}, offer_id=b['id'])
        entry = json.loads(self.conn.execute("SELECT data FROM audit_log WHERE entity_id=? AND action='update'", (b['id'],)).fetchone()[0])
        self.assertEqual(entry['before']['request_type'], 'send_payment')
        again = store.save_offer(self.conn, {**offer(company='ООО Отправить', request_type='send_payment')}, supersedes_id=a['id'])
        self.assertEqual(again['request_type'], 'send_payment')

    def test_export_import_carries_the_type_and_old_files_get_the_default(self):
        store.save_offer(self.conn, offer(company='ООО Отправка', request_type='send_payment'))
        store.save_offer(self.conn, offer(company='ООО Получение'))
        data = store.export_all(self.conn)
        self.assertEqual({o['request_type'] for o in data['offers']}, {'send_payment', 'receive_payment'})
        folder, other_path, _ = make_db(seed=False)
        self.addCleanup(folder.cleanup)
        target = store.connect(other_path)
        store.import_all(target, data, dry_run=False)
        self.assertEqual({o['company']['name']: o['request_type'] for o in store.list_offers(target, {})['items']},
                         {'ООО Отправка': 'send_payment', 'ООО Получение': 'receive_payment'})
        for item in data['offers']:  # файл прежнего выпуска без поля
            item.pop('request_type')
        folder2, third_path, _ = make_db(seed=False)
        self.addCleanup(folder2.cleanup)
        third = store.connect(third_path)
        store.import_all(third, data, dry_run=False)
        self.assertEqual({o['request_type'] for o in store.list_offers(third, {})['items']}, {'receive_payment'})
        data['offers'][0]['request_type'] = 'мусор'
        folder3, fourth_path, _ = make_db(seed=False)
        self.addCleanup(folder3.cleanup)
        with self.assertRaises(store.ValidationError):
            store.import_all(store.connect(fourth_path), data, dry_run=True)

    def test_migration_from_schema_4_keeps_records_and_adds_the_default(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / 'old.db'
        old_schema = store.SCHEMA.replace("request_type TEXT NOT NULL DEFAULT 'receive_payment' CHECK (request_type IN ('receive_payment','send_payment')),\n    ", '')
        self.assertNotIn('request_type', old_schema)
        conn = store.connect(path)
        with store.transaction(conn):
            for statement in old_schema.split(';\n'):
                if statement.strip():
                    conn.execute(statement)
            chat = store.get_or_create_chat(conn, 'Чат', 'telegram')
            company = store.get_or_create_company(conn, 'ООО Старая', '')
            conn.execute("INSERT INTO offers(uid,chat_id,company_id,date,created_at,updated_at) VALUES ('u1',?,?,'2026-11-20','t','t')", (chat, company))
            conn.execute('PRAGMA user_version=4')
        conn.close()
        report = store.init_db(path, CATALOG, None)
        self.assertTrue(report['backup'].endswith('.before-v5.bak'))
        self.assertTrue(Path(report['backup']).exists())
        conn = store.connect(path)
        self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], store.SCHEMA_VERSION)
        items = store.list_offers(conn, {})['items']
        self.assertEqual([(o['company']['name'], o['request_type']) for o in items], [('ООО Старая', 'receive_payment')])
        store.save_offer(conn, offer(company='ООО Новая', request_type='send_payment'))
        with self.assertRaises(sqlite3.IntegrityError):  # ограничение значений действует и после миграции
            conn.execute("UPDATE offers SET request_type='x' WHERE uid='u1'")


class ExportImport(unittest.TestCase):
    def test_round_trip_into_another_database_without_duplicates(self):
        folder, path, _ = make_db()
        self.addCleanup(folder.cleanup)
        source = store.connect(path)
        data = store.export_all(source)
        self.assertEqual((data['format'], data['version']), (store.EXPORT_FORMAT, store.EXPORT_VERSION))
        # Файл соответствует схеме schema/export-v1.schema.json (набор полей каждой записи).
        schema = json.loads((ROOT / 'schema' / 'export-v1.schema.json').read_text(encoding='utf-8'))
        self.assertEqual(set(data), set(schema['required']))
        for key, ref in (('chats', 'chat'), ('companies', 'company'), ('groups', 'group'), ('offers', 'offer')):
            for item in data[key]:
                self.assertTrue(set(schema['$defs'][ref]['required']) <= set(item) <= set(schema['$defs'][ref]['properties']), key)
        other_folder, other_path, _ = make_db(seed=False)
        self.addCleanup(other_folder.cleanup)
        target = store.connect(other_path)
        preview = store.import_all(target, data, dry_run=True)
        self.assertEqual(store.stats(target)['offers'], 0)  # пробный запуск ничего не записывает
        self.assertEqual(preview['created']['offers'], len(data['offers']))
        done = store.import_all(target, data, dry_run=False)
        self.assertEqual(done['created']['offers'], len(data['offers']))
        self.assertEqual(store.stats(target)['offers'], store.stats(source)['offers'])
        again = store.import_all(target, data, dry_run=False)
        self.assertEqual((again['created']['offers'], again['existing']['offers']), (0, len(data['offers'])))
        self.assertEqual(store.stats(target)['chats'], store.stats(source)['chats'])
        self.assertEqual(len(store.list_offers(target, {'q': 'строй-потенциал'})['items']), 1)
        with self.assertRaises(store.ValidationError):
            store.import_all(target, {'format': 'другое'})


if __name__ == '__main__':
    unittest.main()
