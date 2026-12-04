# -*- coding: utf-8 -*-
import hashlib
import hmac
import json
from datetime import datetime, timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

API_PATH = 'odoo.addons.whatsapp_task_bot.models.wa_task_api.requests.post'
PHONE = '380671234567'


class FakeResponse:
    ok = True
    status_code = 200
    text = ''

    def __init__(self, counter):
        self._id = 'wamid.out.%s' % counter

    def json(self):
        return {'messages': [{'id': self._id}]}


class WaTaskBotCommon(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ICP = cls.env['ir.config_parameter'].sudo()
        ICP.set_param('wa_task_bot.phone_number_id', '111')
        ICP.set_param('wa_task_bot.access_token', 'token')
        ICP.set_param('wa_task_bot.app_secret', 'secret')
        ICP.set_param('wa_task_bot.verify_token', 'verify')
        for lang in ('uk_UA', 'ru_RU'):
            cls.env['res.lang']._activate_lang(lang)
        cls.env['ir.module.module']._load_module_terms(
            ['project', 'whatsapp_task_bot'], ['uk_UA', 'ru_RU'], overwrite=True)
        cls.user = new_test_user(cls.env, login='wa_bot_user', groups='project.group_project_user',
                                 name='Bot User', tz='Europe/Kyiv', lang='uk_UA')
        cls.user.wa_task_phone = '+380 (67) 123-45-67'
        cls.other = new_test_user(cls.env, login='wa_bot_other', groups='project.group_project_user',
                                  name='Other User', lang='ru_RU')
        cls.other.wa_task_phone = '+380501112233'
        cls.english = new_test_user(cls.env, login='wa_bot_en', groups='project.group_project_user',
                                    name='English User', lang='en_US')
        cls.english.wa_task_phone = '+14155550100'
        cls.project = cls.env['project.project'].create({
            'name': 'WA Project',
            'type_ids': [(0, 0, {'name': 'New', 'sequence': 1}),
                         (0, 0, {'name': 'Doing', 'sequence': 2}),
                         (0, 0, {'name': 'Done', 'sequence': 3})],
        })

    def setUp(self):
        super().setUp()
        self.sent = []
        counter = iter(range(1, 10000))

        def fake_post(url, json=None, headers=None, timeout=None):
            self.sent.append(json)
            return FakeResponse(next(counter))

        patcher = patch(API_PATH, side_effect=fake_post)
        self.mock_post = patcher.start()
        self.addCleanup(patcher.stop)
        self._msg_counter = 0

    def say(self, text=None, reply_id=None, phone=PHONE):
        self._msg_counter += 1
        msg = {'from': phone, 'id': 'wamid.in.%s.%s' % (id(self), self._msg_counter), 'timestamp': '0'}
        if reply_id:
            msg.update({'type': 'interactive',
                        'interactive': {'type': 'list_reply', 'list_reply': {'id': reply_id, 'title': text or ''}}})
        else:
            msg.update({'type': 'text', 'text': {'body': text}})
        self.sent = []
        self.env['wa.task.bot'].sudo()._process_webhook(self._wrap([msg]))
        return self.sent

    @staticmethod
    def _wrap(messages=None, statuses=None):
        value = {'messaging_product': 'whatsapp', 'metadata': {'phone_number_id': '111'}}
        if messages:
            value['messages'] = messages
        if statuses:
            value['statuses'] = statuses
        return {'object': 'whatsapp_business_account',
                'entry': [{'id': 'waba', 'changes': [{'field': 'messages', 'value': value}]}]}

    @staticmethod
    def bodies(payloads):
        result = []
        for p in payloads:
            if p['type'] == 'text':
                result.append(p['text']['body'])
            elif p['type'] == 'interactive':
                result.append(p['interactive']['body']['text'])
            elif p['type'] == 'template':
                result.append(p['template']['components'][0]['parameters'][0]['text'])
        return '\n'.join(result)

    def session(self):
        return self.env['wa.task.session'].sudo().search([('user_id', '=', self.user.id)])


@tagged('post_install', '-at_install')
class TestWaTaskBotConversation(WaTaskBotCommon):

    def test_unknown_number(self):
        sent = self.say('меню', phone='15550000000')
        self.assertEqual(len(sent), 1)
        self.assertIn('not linked', self.bodies(sent))

    def test_menu_and_projects(self):
        sent = self.say('Меню')
        self.assertEqual(sent[0]['interactive']['type'], 'button')
        self.assertIn('Bot User', self.bodies(sent))
        sent = self.say('проекты')
        self.assertEqual(sent[0]['interactive']['type'], 'list')
        rows = sent[0]['interactive']['action']['sections'][0]['rows']
        self.assertIn('project:%s' % self.project.id, [r['id'] for r in rows])

    def test_full_task_flow(self):
        self.say(reply_id='project:%s' % self.project.id)
        self.assertEqual(self.session().project_id, self.project)

        self.say('новая Подготовить договор')
        task = self.env['project.task'].search([('name', '=', 'Подготовить договор')])
        self.assertEqual(task.project_id, self.project)
        self.assertEqual(task.user_ids, self.user)
        self.assertEqual(self.session().task_id, task)

        self.say('подзадача Согласовать смету')
        self.assertEqual(task.child_ids.name, 'Согласовать смету')

        self.say('чек Позвонить клиенту')
        self.say('+ Отправить счёт; Получить подпись')
        self.assertEqual(task.checklist_ids.mapped('name'),
                         ['Позвонить клиенту', 'Отправить счёт', 'Получить подпись'])
        self.assertEqual(task.checklist_count, 3)

        self.say('сделано 1 3')
        self.assertEqual(task.checklist_ids.mapped('state'), ['done', 'todo', 'done'])
        self.assertAlmostEqual(task.checklist_progress, 200 / 3, places=2)
        self.assertEqual(task.checklist_ids[0].done_user_id, self.user)

        self.say('в работе 2')
        self.assertEqual(task.checklist_ids[1].state, 'in_progress')

        sent = self.say('задача')
        self.assertIn('Чек-лист (2/3', self.bodies(sent))
        self.assertIn('Согласовать смету', self.bodies(sent))

        self.say('этап 2')
        self.assertEqual(task.stage_id.name, 'Doing')

        self.say('статус изменения')
        self.assertEqual(task.state, '02_changes_requested')

        self.say('коммент Клиент подтвердил')
        self.assertIn('Клиент подтвердил', task.message_ids.mapped('body')[0])

        self.say(reply_id='task_done:%s' % task.id)
        self.assertEqual(task.state, '1_done')

    def test_checklist_interactive_and_delete(self):
        task = self.env['project.task'].create({'name': 'T', 'project_id': self.project.id,
                                                'user_ids': [(4, self.user.id)]})
        item = self.env['project.task.checklist'].create({'task_id': task.id, 'name': 'Item'})
        self.say(reply_id='ci:%s:done' % item.id)
        self.assertEqual(item.state, 'done')
        self.say('удалить 1')
        self.assertFalse(item.exists())

    def test_errors_are_reported(self):
        sent = self.say('пункт без завдання')
        self.assertIn('Спочатку відкрийте завдання', self.bodies(sent))
        sent = self.say('абракадабра')
        self.assertIn('Невідома команда', self.bodies(sent))
        sent = self.say('завдання 999999')
        self.assertIn('не знайдено', self.bodies(sent))

    def test_access_rights_respected(self):
        private = self.env['project.project'].create({'name': 'Private', 'privacy_visibility': 'followers'})
        secret = self.env['project.task'].create({'name': 'Secret', 'project_id': private.id})
        sent = self.say('задача %s' % secret.id)
        self.assertIn('⚠️', self.bodies(sent))
        self.assertNotIn('Secret', self.bodies(sent))
        self.assertFalse(self.session().task_id)

    def test_duplicate_delivery_processed_once(self):
        msg = {'from': PHONE, 'id': 'wamid.dup', 'type': 'text', 'text': {'body': 'меню'}}
        Bot = self.env['wa.task.bot'].sudo()
        Bot._process_webhook(self._wrap([msg]))
        Bot._process_webhook(self._wrap([msg]))
        self.assertEqual(len(self.sent), 1)

    def test_status_webhook(self):
        self.say('меню')
        out = self.env['wa.task.message'].search([('direction', '=', 'out')], limit=1)
        Bot = self.env['wa.task.bot'].sudo()
        Bot._process_webhook(self._wrap(statuses=[{'id': out.wa_message_id, 'status': 'read'}]))
        self.assertEqual(out.state, 'read')
        Bot._process_webhook(self._wrap(statuses=[{'id': out.wa_message_id, 'status': 'delivered'}]))
        self.assertEqual(out.state, 'read')


@tagged('post_install', '-at_install')
class TestWaTaskBotLanguages(WaTaskBotCommon):

    def test_reply_language_follows_user(self):
        self.assertIn('Команди бота завдань', self.bodies(self.say('допомога')))
        self.assertIn('Команды бота задач', self.bodies(self.say('помощь', phone='380501112233')))
        self.assertIn('Task bot commands', self.bodies(self.say('help', phone='14155550100')))
        # commands of every language are understood whatever the user language is
        self.assertIn('Команди бота завдань', self.bodies(self.say('help')))
        sent = self.say('проекти')
        self.assertEqual(sent[0]['interactive']['action']['button'], 'Проекти')

    def test_ukrainian_conversation(self):
        self.say('проект %s' % self.project.id)
        sent = self.say('нове Підготувати кошторис')
        self.assertIn('Створено завдання', self.bodies(sent))
        task = self.session().task_id
        self.say('пункт Зателефонувати; Надіслати рахунок')
        self.assertEqual(task.checklist_count, 2)
        sent = self.say('виконано 1')
        self.assertEqual(task.checklist_ids[0].state, 'done')
        self.assertIn('Виконано', self.bodies(sent))
        sent = self.say('нагадати 2 через 3год')
        self.assertIn('Нагадаю', self.bodies(sent))
        self.assertTrue(task.checklist_ids[1].reminder_datetime)
        sent = self.say('термін завтра 18:00')
        self.assertIn('Термін завдання', self.bodies(sent))
        self.say('статус зміни')
        self.assertEqual(task.state, '02_changes_requested')

    def test_notifications_in_recipient_language(self):
        task = self.env['project.task'].with_user(self.other).create({
            'name': 'Мовне', 'project_id': self.project.id,
            'user_ids': [(4, self.user.id), (4, self.english.id)]})
        Message = self.env['wa.task.message']
        uk = Message.search([('user_id', '=', self.user.id), ('state', '=', 'queued')])
        en = Message.search([('user_id', '=', self.english.id), ('state', '=', 'queued')])
        self.assertIn('Вам призначено завдання', uk.body)
        self.assertIn('Призначив: Other User', uk.body)
        self.assertIn('A task was assigned to you', en.body)
        item = self.env['project.task.checklist'].create({
            'task_id': task.id, 'name': 'Пункт', 'user_id': self.user.id,
            'reminder_datetime': fields.Datetime.now() - timedelta(minutes=1)})
        self.env['project.task.checklist']._cron_send_reminders()
        reminder = Message.search([('user_id', '=', self.user.id), ('body', 'ilike', 'Нагадування по чек-листу')])
        self.assertEqual(len(reminder), 1)
        self.assertTrue(item.reminder_sent)


@tagged('post_install', '-at_install')
class TestWaTaskBotDates(WaTaskBotCommon):

    def parse(self, text, now):
        return self.env['wa.task.bot'].with_user(self.user)._parse_datetime(text, now=now)

    def test_parse_datetime(self):
        now = datetime(2026, 12, 4, 10, 0)  # UTC; Kyiv = UTC+2 in winter
        self.assertEqual(self.parse('завтра 10:00', now), datetime(2026, 12, 5, 8, 0))
        self.assertEqual(self.parse('25.12 14:30', now), datetime(2026, 12, 25, 12, 30))
        self.assertEqual(self.parse('25.12', now), datetime(2026, 12, 25, 7, 0))
        self.assertEqual(self.parse('01.02', now), datetime(2027, 2, 1, 7, 0))
        self.assertEqual(self.parse('2027-03-01 18:00', now), datetime(2027, 3, 1, 16, 0))
        self.assertEqual(self.parse('10.01.27 08:15', now), datetime(2027, 1, 10, 6, 15))
        self.assertEqual(self.parse('через 2ч', now), now + timedelta(hours=2))
        self.assertEqual(self.parse('через 30 мин', now), now + timedelta(minutes=30))
        self.assertEqual(self.parse('через 3д', now), now + timedelta(days=3))
        self.assertEqual(self.parse('сегодня 18:00', now), datetime(2026, 12, 4, 16, 0))
        with self.assertRaises(Exception):
            self.parse('когда-нибудь', now)


@tagged('post_install', '-at_install')
class TestWaTaskBotNotifications(WaTaskBotCommon):

    def test_reminders_and_queue(self):
        self.say(reply_id='project:%s' % self.project.id)
        self.say('новая Отчёт')
        task = self.session().task_id
        self.say('чек Собрать данные')
        self.say('напомнить 1 через 1ч')
        item = task.checklist_ids
        self.assertTrue(item.reminder_datetime)
        self.say('напомнить через 2ч')
        self.assertTrue(task.wa_reminder_datetime)

        Message = self.env['wa.task.message']
        # not due yet
        self.env['project.task.checklist']._cron_send_reminders()
        self.assertFalse(Message.search([('state', '=', 'queued')]))

        item.reminder_datetime = fields.Datetime.now() - timedelta(minutes=1)
        task.wa_reminder_datetime = fields.Datetime.now() - timedelta(minutes=1)
        self.env['project.task.checklist']._cron_send_reminders()
        queued = Message.search([('state', '=', 'queued')])
        self.assertEqual(len(queued), 2)
        self.assertTrue(item.reminder_sent)
        self.assertTrue(task.wa_reminder_sent)

        self.sent = []
        self.env['wa.task.api']._cron_send_queue()
        self.assertEqual(len(self.sent), 2)
        # user wrote recently -> free-form text inside the 24h window
        self.assertEqual({p['type'] for p in self.sent}, {'text'})
        self.assertIn('Собрать данные', self.bodies(self.sent))
        self.assertTrue(all(m.state == 'sent' for m in queued))

    def test_template_outside_window_and_assignment(self):
        self.env['ir.config_parameter'].sudo().set_param('wa_task_bot.template_name', 'task_notification')
        task = self.env['project.task'].with_user(self.user).create({
            'name': 'Assigned', 'project_id': self.project.id, 'user_ids': [(4, self.other.id)]})
        queued = self.env['wa.task.message'].search([('state', '=', 'queued'), ('user_id', '=', self.other.id)])
        self.assertEqual(len(queued), 1)
        self.assertIn('Вам назначена задача', queued.body)  # recipient is Russian-speaking

        task.with_user(self.user).write({'stage_id': self.project.type_ids[1].id})
        queued = self.env['wa.task.message'].search([('state', '=', 'queued'), ('user_id', '=', self.other.id)])
        self.assertEqual(len(queued), 2)

        self.sent = []
        self.env['wa.task.api']._cron_send_queue()
        self.assertEqual([p['type'] for p in self.sent], ['template', 'template'])
        param = self.sent[0]['template']['components'][0]['parameters'][0]['text']
        self.assertNotIn('\n', param)

    def test_no_self_notification(self):
        self.env['project.task'].with_user(self.user).create({
            'name': 'Mine', 'project_id': self.project.id, 'user_ids': [(4, self.user.id)]})
        self.assertFalse(self.env['wa.task.message'].search([('state', '=', 'queued')]))


@tagged('post_install', '-at_install')
class TestWaTaskBotWebhook(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ICP = cls.env['ir.config_parameter'].sudo()
        ICP.set_param('wa_task_bot.app_secret', 'secret')
        ICP.set_param('wa_task_bot.verify_token', 'verify')
        ICP.set_param('wa_task_bot.phone_number_id', '111')

    def test_verify(self):
        ok = self.url_open('/wa_task_bot/webhook?hub.mode=subscribe&hub.verify_token=verify&hub.challenge=42')
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.text, '42')
        bad = self.url_open('/wa_task_bot/webhook?hub.mode=subscribe&hub.verify_token=wrong&hub.challenge=42')
        self.assertEqual(bad.status_code, 403)

    def test_signature(self):
        body = json.dumps({'object': 'whatsapp_business_account', 'entry': []}).encode()
        bad = self.url_open('/wa_task_bot/webhook', data=body,
                            headers={'X-Hub-Signature-256': 'sha256=deadbeef',
                                     'Content-Type': 'application/json'})
        self.assertEqual(bad.status_code, 403)
        signature = 'sha256=' + hmac.new(b'secret', body, hashlib.sha256).hexdigest()
        ok = self.url_open('/wa_task_bot/webhook', data=body,
                           headers={'X-Hub-Signature-256': signature, 'Content-Type': 'application/json'})
        self.assertEqual(ok.status_code, 200)
