# -*- coding: utf-8 -*-
"""Conversation logic of the WhatsApp task bot.

Every command is executed with the Odoo user linked to the sender's
WhatsApp number (``with_user``), so the usual access rights and record
rules of the Project app apply.
"""
import json
import logging
import re
from datetime import datetime, time, timedelta

import pytz

from odoo import api, fields, models
from odoo.exceptions import AccessError, MissingError, UserError, ValidationError

from .project_task import TASK_STATE_LABELS_RU
from .project_task_checklist import CHECKLIST_LABELS_RU

_logger = logging.getLogger(__name__)

CLOSED_TASK_STATES = ('1_done', '1_canceled')
LIST_LIMIT = 10
DEFAULT_TIME = time(9, 0)

# Task statuses that can be set from WhatsApp (04_waiting_normal is computed)
TASK_STATE_WORDS = {
    '01_in_progress': ('в работе', 'в роботі', 'работа', 'progress', 'in progress'),
    '02_changes_requested': ('изменения', 'доработка', 'зміни', 'changes'),
    '03_approved': ('одобрено', 'утверждено', 'схвалено', 'approved'),
    '1_done': ('готово', 'выполнено', 'сделано', 'виконано', 'done'),
    '1_canceled': ('отменено', 'отмена', 'скасовано', 'cancel', 'canceled', 'cancelled'),
}

HELP_TEXT = """🤖 *Команды бота задач*

*Навигация*
• меню — главное меню
• проекты — список проектов
• проект 5 — открыть проект №5
• задачи — мои открытые задачи
• задача 12 (или #12) — открыть задачу
• назад — к родительской задаче / проекту

*Создание*
• новая <название> — задача в текущем проекте
• подзадача <название> — подзадача текущей задачи
• подзадачи — список подзадач
• коммент <текст> — комментарий к задаче

*Чек-лист текущей задачи*
• чеклист — показать
• чек <текст> (или + <текст>) — добавить пункт
• сделано 1 3 — отметить пункты выполненными
• в работе 2 / вернуть 2 / отмена 2 — сменить статус пункта
• удалить 2 — удалить пункт

*Статусы и сроки*
• этапы — этапы проекта, этап 2 — перевести задачу
• статус готово | в работе | изменения | одобрено | отменено
• готово — закрыть задачу
• срок 25.12 18:00 — срок задачи
• напомнить завтра 10:00 — напоминание по задаче
• напомнить 2 через 3ч — напоминание по пункту 2 чек-листа

Даты: сегодня, завтра, послезавтра, 25.12, 25.12.2026 14:30, 2026-12-25, через 30м / 2ч / 3д."""

# (alias phrases, handler) — the longest matching phrase wins
COMMANDS = [
    (('меню', 'menu', 'start', 'старт', 'привет', 'hi', 'hello', 'привіт'), '_cmd_menu'),
    (('help', 'помощь', 'допомога', 'команды', 'команди', '?'), '_cmd_help'),
    (('проекты', 'проекти', 'projects'), '_cmd_projects'),
    (('проект', 'project'), '_cmd_project'),
    (('задачи', 'мои задачи', 'мої задачі', 'tasks', 'my tasks'), '_cmd_my_tasks'),
    (('задача', 'задачу', 'завдання', 'task'), '_cmd_task'),
    (('новая', 'новая задача', 'нова', 'нова задача', 'нове завдання', 'new', 'new task', 'создать'),
     '_cmd_new_task'),
    (('подзадача', 'підзадача', 'subtask', 'sub'), '_cmd_subtask'),
    (('подзадачи', 'підзадачі', 'subtasks'), '_cmd_subtasks'),
    (('чеклист', 'чек-лист', 'чек лист', 'checklist', 'список'), '_cmd_checklist'),
    (('чек', 'пункт', 'check', 'add', '+'), '_cmd_check_add'),
    (('сделано', 'выполнено', 'готово', 'done', 'виконано', 'зроблено'), '_cmd_done'),
    (('в работе', 'в роботі', 'начать', 'progress'), '_cmd_check_progress'),
    (('вернуть', 'todo', 'повернути'), '_cmd_check_todo'),
    (('отмена', 'отменить', 'скасувати', 'cancel'), '_cmd_check_cancel'),
    (('удалить', 'видалити', 'delete'), '_cmd_check_delete'),
    (('напомнить', 'напоминание', 'нагадати', 'remind'), '_cmd_remind'),
    (('срок', 'дедлайн', 'термін', 'deadline'), '_cmd_deadline'),
    (('этапы', 'етапи', 'stages'), '_cmd_stages'),
    (('этап', 'етап', 'stage'), '_cmd_stage'),
    (('статус', 'status'), '_cmd_status'),
    (('коммент', 'комментарий', 'коментар', 'comment'), '_cmd_comment'),
    (('назад', 'back'), '_cmd_back'),
]


def _text(body):
    return {'type': 'text', 'body': body}


def _buttons(body, buttons):
    return {'type': 'buttons', 'body': body, 'buttons': buttons}


def _list(body, button, section, rows):
    return {'type': 'list', 'body': body, 'button': button, 'section': section, 'rows': rows}


def _build_alias_index():
    index = []
    for aliases, handler in COMMANDS:
        for alias in aliases:
            index.append((tuple(alias.split()), handler))
    index.sort(key=lambda item: -len(item[0]))
    return index


ALIAS_INDEX = _build_alias_index()


class BotError(UserError):
    """A user mistake reported back to WhatsApp as is."""


class WaTaskBot(models.AbstractModel):
    _name = 'wa.task.bot'
    _description = 'WhatsApp task bot'

    # ------------------------------------------------------------------
    # Webhook entry point (called with sudo)
    # ------------------------------------------------------------------
    @api.model
    def _process_webhook(self, data):
        Message = self.env['wa.task.message'].sudo()
        for entry in data.get('entry') or []:
            for change in entry.get('changes') or []:
                value = change.get('value') or {}
                for status in value.get('statuses') or []:
                    self._process_status(status)
                for msg in value.get('messages') or []:
                    wamid = msg.get('id')
                    if wamid and Message.search_count([('wa_message_id', '=', wamid), ('direction', '=', 'in')]):
                        continue  # Meta retries deliveries: process each message once
                    try:
                        with self.env.cr.savepoint():
                            self._process_inbound(msg)
                    except Exception:
                        _logger.exception('WhatsApp task bot: failed to process message %s', wamid)

    @api.model
    def _process_status(self, status):
        state = status.get('status')
        if state not in ('sent', 'delivered', 'read', 'failed') or not status.get('id'):
            return
        message = self.env['wa.task.message'].sudo().search(
            [('wa_message_id', '=', status['id']), ('direction', '=', 'out')], limit=1)
        if not message:
            return
        vals = {'state': state}
        if state == 'failed':
            errors = status.get('errors') or [{}]
            err = errors[0]
            vals['error'] = ' '.join(filter(None, [
                str(err.get('code') or ''), err.get('title'), (err.get('error_data') or {}).get('details')]))
        # never downgrade read -> delivered when webhooks arrive out of order
        order = ['queued', 'sent', 'delivered', 'read']
        if state != 'failed' and message.state in order and order.index(message.state) > order.index(state):
            return
        message.write(vals)

    @api.model
    def _process_inbound(self, msg):
        phone = msg.get('from')
        mtype = msg.get('type')
        text, reply_id = None, None
        if mtype == 'text':
            text = (msg.get('text') or {}).get('body')
        elif mtype == 'interactive':
            interactive = msg.get('interactive') or {}
            choice = interactive.get('button_reply') or interactive.get('list_reply') or {}
            reply_id, text = choice.get('id'), choice.get('title')
        elif mtype == 'button':  # quick reply button of a template
            button = msg.get('button') or {}
            reply_id, text = button.get('payload'), button.get('text')

        user = self.env['res.users']._wa_task_find_by_phone(phone)
        self.env['wa.task.message'].sudo().create({
            'direction': 'in',
            'phone': phone,
            'user_id': user.id or False,
            'message_type': 'interactive' if reply_id else ('text' if mtype == 'text' else 'other'),
            'body': text or '[%s]' % mtype,
            'payload': json.dumps(msg, ensure_ascii=False),
            'state': 'received',
            'wa_message_id': msg.get('id'),
        })
        Api = self.env['wa.task.api']
        if not user:
            Api.send_reply(phone, _text(
                'Этот номер WhatsApp не привязан к пользователю Odoo. '
                'Попросите администратора указать номер в карточке пользователя '
                '(вкладка «WhatsApp»).'))
            return
        session = self.env['wa.task.session']._get_for_user(user)
        session.last_inbound = fields.Datetime.now()
        if not text and not reply_id:
            Api.send_reply(phone, _text('Я понимаю только текстовые сообщения и кнопки. Напишите «меню».'), user)
            return

        bot = self.with_user(user).with_context(tz=user.tz or 'UTC', lang=user.lang)
        try:
            with self.env.cr.savepoint():
                replies = bot._dispatch(session, text or '', reply_id)
        except (UserError, AccessError, ValidationError, MissingError) as e:
            replies = [_text('⚠️ %s' % (e.args[0] if e.args else e))]
        task = session.task_id
        for reply in replies:
            Api.send_reply(phone, reply, user=user, task=task)

    # ------------------------------------------------------------------
    # Dispatching
    # ------------------------------------------------------------------
    def _dispatch(self, session, text, reply_id=None):
        session = session.sudo()
        if reply_id:
            replies = self._dispatch_reply_id(session, reply_id)
            if replies is not None:
                return replies
        text = (text or '').strip()
        if not text:
            return self._cmd_menu(session, '')
        match = re.match(r'^#\s*(\d+)$', text)
        if match:
            return self._cmd_task(session, match.group(1))
        if text.startswith('+') and len(text) > 1:
            return self._cmd_check_add(session, text[1:].strip())
        words = text.split()
        lowered = tuple(w.lower().strip('.,!:;') for w in words)
        for alias, handler in ALIAS_INDEX:
            if lowered[:len(alias)] == alias:
                arg = ' '.join(words[len(alias):]).strip()
                return getattr(self, handler)(session, arg)
        return [_text('Не понял команду «%s». Напишите «помощь» для списка команд или «меню».'
                      % (text if len(text) < 60 else text[:60] + '…'))]

    def _dispatch_reply_id(self, session, reply_id):
        parts = reply_id.split(':')
        action, args = parts[0], parts[1:]
        simple = {
            'menu': self._cmd_menu, 'help': self._cmd_help, 'projects': self._cmd_projects,
            'tasks': self._cmd_my_tasks, 'checklist': self._cmd_checklist,
            'subtasks': self._cmd_subtasks, 'stages': self._cmd_stages, 'status': self._cmd_status,
            'back': self._cmd_back,
        }
        if action in simple and not args:
            return simple[action](session, '')
        if action == 'project' and args:
            return self._cmd_project(session, args[0])
        if action == 'task' and args:
            return self._cmd_task(session, args[0])
        if action == 'task_done' and args:
            self._open_task(session, args[0])
            return self._cmd_status(session, 'готово')
        if action == 'stage' and len(args) == 2:
            self._open_task(session, args[0])
            return self._set_stage(session, self.env['project.task.type'].browse(int(args[1])))
        if action == 'state' and len(args) == 2:
            self._open_task(session, args[0])
            return self._set_task_state(session, args[1])
        if action == 'ci' and len(args) == 2:
            item = self.env['project.task.checklist'].browse(int(args[0])).exists()
            if not item:
                raise BotError('Пункт чек-листа не найден.')
            self._open_task(session, str(item.task_id.id))
            item.write({'state': args[1]})
            return self._cmd_checklist(session, '')
        return None

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    @api.model
    def _user_tz(self, user=None):
        user = user or self.env.user
        tz_name = (user.tz if user else None) or self.env.context.get('tz') or 'UTC'
        try:
            return pytz.timezone(tz_name)
        except pytz.UnknownTimeZoneError:
            return pytz.utc

    @api.model
    def _fmt_dt(self, value, user=None):
        if not value:
            return ''
        if not isinstance(value, datetime):
            return value.strftime('%d.%m.%Y')
        local = pytz.utc.localize(value).astimezone(self._user_tz(user))
        return local.strftime('%d.%m.%Y %H:%M')

    @api.model
    def _parse_datetime(self, text, now=None):
        """Parse a human date/time in the user's timezone; return naive UTC datetime."""
        tz = self._user_tz()
        now_utc = now or fields.Datetime.now()
        now_local = pytz.utc.localize(now_utc).astimezone(tz).replace(tzinfo=None)
        raw = (text or '').strip().lower()
        if not raw:
            raise BotError('Укажите дату, например: завтра 10:00, 25.12 14:30, через 2ч.')

        rel = re.match(r'^через\s*(\d+)\s*(м|мин|минут[уы]?|хв|хвилин[уи]?|m|min|ч|час|часа|часов|год|годин[уи]?|h|д|дн|дня|дней|день|днів|d)\.?$', raw)
        if rel:
            amount, unit = int(rel.group(1)), rel.group(2)
            if unit[0] in 'мхm':
                delta = timedelta(minutes=amount)
            elif unit[0] in 'чгh':
                delta = timedelta(hours=amount)
            else:
                delta = timedelta(days=amount)
            return now_utc.replace(microsecond=0) + delta

        time_match = re.search(r'(?:^|\s)(\d{1,2})[:.](\d{2})$', raw)
        at = DEFAULT_TIME
        date_part = raw
        if time_match and not re.fullmatch(r'\d{1,2}\.\d{2}', raw):
            hour, minute = int(time_match.group(1)), int(time_match.group(2))
            if hour > 23 or minute > 59:
                raise BotError('Неверное время: %s' % time_match.group(0))
            at = time(hour, minute)
            date_part = raw[:time_match.start()].strip()

        today = now_local.date()
        words = {
            '': today, 'сегодня': today, 'сьогодні': today, 'today': today,
            'завтра': today + timedelta(days=1), 'tomorrow': today + timedelta(days=1),
            'послезавтра': today + timedelta(days=2), 'післязавтра': today + timedelta(days=2),
        }
        if date_part in words:
            day = words[date_part]
        else:
            day = None
            iso = re.fullmatch(r'(\d{4})-(\d{1,2})-(\d{1,2})', date_part)
            dmy = re.fullmatch(r'(\d{1,2})[./](\d{1,2})(?:[./](\d{2,4}))?', date_part)
            try:
                if iso:
                    day = datetime(int(iso.group(1)), int(iso.group(2)), int(iso.group(3))).date()
                elif dmy:
                    year = dmy.group(3)
                    year = int(year) + (2000 if year and len(year) == 2 else 0) if year else today.year
                    day = datetime(year, int(dmy.group(2)), int(dmy.group(1))).date()
                    if not dmy.group(3) and day < today:
                        day = day.replace(year=today.year + 1)
            except ValueError:
                day = None
            if not day:
                raise BotError('Не понял дату «%s». Примеры: завтра 10:00, 25.12 14:30, '
                               '2026-12-25, через 2ч.' % text.strip())
        local_dt = tz.localize(datetime.combine(day, at))
        return local_dt.astimezone(pytz.utc).replace(tzinfo=None)

    def _int_arg(self, arg, what):
        arg = (arg or '').strip().lstrip('#')
        if not arg.isdigit():
            raise BotError('Укажите номер %s, например: %s 5' % (what[0], what[1]))
        return int(arg)

    def _open_task(self, session, arg):
        task_id = self._int_arg(arg, ('задачи', 'задача'))
        task = self.env['project.task'].browse(task_id).exists()
        if not task:
            raise BotError('Задача #%s не найдена.' % task_id)
        task.check_access('read')
        session.write({'task_id': task.id, 'project_id': task.project_id.id or session.project_id.id})
        return task

    def _current_task(self, session):
        task = session.task_id.with_env(self.env).exists()
        if not task:
            raise BotError('Сначала откройте задачу: «задача <номер>» или «задачи».')
        task.check_access('read')
        return task

    def _current_project(self, session):
        project = session.project_id.with_env(self.env).exists()
        if not project:
            raise BotError('Сначала выберите проект: «проекты».')
        project.check_access('read')
        return project

    def _checklist_items(self, task, numbers_arg):
        items = task.checklist_ids
        if not items:
            raise BotError('Чек-лист задачи пуст. Добавьте пункт: «чек <текст>».')
        numbers = re.findall(r'\d+', numbers_arg or '')
        if not numbers:
            raise BotError('Укажите номер пункта чек-листа, например: сделано 2')
        selected = self.env['project.task.checklist']
        for number in numbers:
            index = int(number)
            if not 1 <= index <= len(items):
                raise BotError('Нет пункта №%s. В чек-листе %s пункт(ов).' % (index, len(items)))
            selected |= items[index - 1]
        return selected

    def _task_row(self, task):
        desc = [task.stage_id.name or '']
        if task.date_deadline:
            desc.append('до %s' % self._fmt_dt(task.date_deadline))
        if task.project_id:
            desc.append(task.project_id.name)
        return ('task:%s' % task.id, '#%s %s' % (task.id, task.name), ' · '.join(filter(None, desc)))

    def _tasks_reply(self, body, tasks, total):
        if not tasks:
            return [_buttons(body + '\n\nОткрытых задач нет.', [('projects', '📁 Проекты'), ('menu', '🏠 Меню')])]
        lines = [body, '']
        lines += ['#%s %s' % (t.id, t.name) for t in tasks]
        if total > len(tasks):
            lines.append('… и ещё %s. Откройте задачу командой «задача <номер>».' % (total - len(tasks)))
        return [_list('\n'.join(lines), 'Задачи', 'Задачи', [self._task_row(t) for t in tasks])]

    def _task_card(self, task):
        lines = ['📌 *#%s %s*' % (task.id, task.name)]
        if task.project_id:
            lines.append('Проект: %s' % task.project_id.name)
        if task.parent_id:
            lines.append('Родительская: #%s %s' % (task.parent_id.id, task.parent_id.name))
        lines.append('Этап: %s | Статус: %s' % (
            task.stage_id.name or '—', TASK_STATE_LABELS_RU.get(task.state, task.state)))
        if task.date_deadline:
            lines.append('Срок: %s' % self._fmt_dt(task.date_deadline))
        if task.user_ids:
            lines.append('Исполнители: %s' % ', '.join(task.user_ids.mapped('name')))
        if task.wa_reminder_datetime and not task.wa_reminder_sent:
            lines.append('⏰ Напоминание: %s' % self._fmt_dt(task.wa_reminder_datetime))
        subtasks = task.child_ids
        if subtasks:
            lines.append('\n*Подзадачи (%s):*' % len(subtasks))
            for sub in subtasks[:LIST_LIMIT]:
                mark = '✅' if sub.state in CLOSED_TASK_STATES else '▫️'
                lines.append('%s #%s %s — %s' % (mark, sub.id, sub.name, sub.stage_id.name or ''))
        items = task.checklist_ids
        if items:
            lines.append('\n*Чек-лист (%s/%s, %d%%):*' % (
                task.checklist_done_count, task.checklist_count, task.checklist_progress))
            lines += [item._wa_line(i) for i, item in enumerate(items, 1)]
        body = '\n'.join(lines)
        if task.state in CLOSED_TASK_STATES:
            buttons = [('stages', '📊 Этапы'), ('status', '🔁 Статус'), ('back', '⬅️ Назад')]
        else:
            buttons = [('task_done:%s' % task.id, '✅ Готово'), ('stages', '📊 Этапы'), ('status', '🔁 Статус')]
        hint = 'Команды: чек <текст>, сделано <№>, подзадача <название>, срок <дата>, напомнить <дата>.'
        if len(body) + len(hint) + 2 > 1000:
            return [_text(body), _buttons(hint, buttons)]
        return [_buttons(body + '\n\n' + hint, buttons)]

    def _checklist_reply(self, task):
        items = task.checklist_ids
        if not items:
            return [_text('Чек-лист задачи #%s пуст.\nДобавьте пункт: «чек <текст>» или «+ <текст>».' % task.id)]
        header = '☑️ Чек-лист #%s %s (%s/%s, %d%%)' % (
            task.id, task.name, task.checklist_done_count, task.checklist_count, task.checklist_progress)
        lines = [header, ''] + [item._wa_line(i) for i, item in enumerate(items, 1)]
        lines.append('\nОтметить: «сделано 1 2», статус: «в работе 3», напоминание: «напомнить 1 завтра 10:00».')
        open_items = [(i, item) for i, item in enumerate(items, 1) if item.state not in ('done', 'cancelled')]
        if not open_items:
            return [_text('\n'.join(lines))]
        rows = [('ci:%s:done' % item.id, '%s. %s' % (i, item.name), 'Отметить выполненным')
                for i, item in open_items[:LIST_LIMIT]]
        return [_list('\n'.join(lines), 'Отметить', 'Невыполненные', rows)]

    # ------------------------------------------------------------------
    # Commands
    # ------------------------------------------------------------------
    def _cmd_menu(self, session, arg):
        lines = ['Здравствуйте, %s! 👋' % self.env.user.name]
        if session.project_id:
            lines.append('Текущий проект: %s' % session.project_id.name)
        if session.task_id:
            lines.append('Текущая задача: #%s %s' % (session.task_id.id, session.task_id.name))
        lines.append('\nВыберите действие или напишите «помощь».')
        return [_buttons('\n'.join(lines), [
            ('projects', '📁 Проекты'), ('tasks', '📋 Мои задачи'), ('help', '❓ Команды')])]

    def _cmd_help(self, session, arg):
        return [_text(HELP_TEXT)]

    def _cmd_projects(self, session, arg):
        if arg:
            return self._cmd_project(session, arg)
        Project = self.env['project.project']
        domain = [('active', '=', True)]
        total = Project.search_count(domain)
        projects = Project.search(domain, order='sequence, name, id', limit=LIST_LIMIT)
        if not projects:
            return [_text('Нет доступных проектов.')]
        lines = ['📁 Проекты (%s):' % total, '']
        lines += ['%s. %s' % (p.id, p.name) for p in projects]
        if total > len(projects):
            lines.append('… и ещё %s. Откройте проект командой «проект <номер>».' % (total - len(projects)))
        rows = [('project:%s' % p.id, p.name, '№%s · задач: %s' % (p.id, p.task_count)) for p in projects]
        return [_list('\n'.join(lines), 'Проекты', 'Проекты', rows)]

    def _cmd_project(self, session, arg):
        if not arg and session.project_id:
            project = self._current_project(session)
        else:
            project_id = self._int_arg(arg, ('проекта', 'проект'))
            project = self.env['project.project'].browse(project_id).exists()
            if not project:
                raise BotError('Проект №%s не найден.' % project_id)
            project.check_access('read')
        session.write({'project_id': project.id, 'task_id': False})
        Task = self.env['project.task']
        domain = [('project_id', '=', project.id), ('parent_id', '=', False),
                  ('state', 'not in', CLOSED_TASK_STATES)]
        total = Task.search_count(domain)
        tasks = Task.search(domain, order='priority desc, date_deadline asc, id desc', limit=LIST_LIMIT)
        body = '📁 *%s*\nОткрытых задач: %s\nСоздать задачу: «новая <название>».' % (project.name, total)
        return self._tasks_reply(body, tasks, total)

    def _cmd_my_tasks(self, session, arg):
        if arg:
            return self._cmd_task(session, arg)
        Task = self.env['project.task']
        domain = [('user_ids', 'in', self.env.uid), ('state', 'not in', CLOSED_TASK_STATES)]
        total = Task.search_count(domain)
        tasks = Task.search(domain, order='date_deadline asc, priority desc, id desc', limit=LIST_LIMIT)
        return self._tasks_reply('📋 Мои открытые задачи: %s' % total, tasks, total)

    def _cmd_task(self, session, arg):
        if not arg:
            if session.task_id:
                return self._task_card(self._current_task(session))
            return self._cmd_my_tasks(session, '')
        return self._task_card(self._open_task(session, arg))

    def _cmd_new_task(self, session, arg):
        if not arg:
            raise BotError('Укажите название: «новая Подготовить договор».')
        project = self._current_project(session)
        task = self.env['project.task'].create({
            'name': arg,
            'project_id': project.id,
            'user_ids': [(4, self.env.uid)],
        })
        session.task_id = task
        return [_text('✅ Создана задача #%s в проекте «%s».' % (task.id, project.name))] + self._task_card(task)

    def _cmd_subtask(self, session, arg):
        if not arg:
            raise BotError('Укажите название: «подзадача Согласовать смету».')
        parent = self._current_task(session)
        task = self.env['project.task'].create({
            'name': arg,
            'parent_id': parent.id,
            'project_id': parent.project_id.id,
            'user_ids': [(4, self.env.uid)],
        })
        return [_text('✅ Создана подзадача #%s для #%s «%s».\nОткрыть: «задача %s».'
                      % (task.id, parent.id, parent.name, task.id))]

    def _cmd_subtasks(self, session, arg):
        task = self._current_task(session)
        subtasks = task.child_ids
        if not subtasks:
            return [_text('У задачи #%s нет подзадач.\nСоздать: «подзадача <название>».' % task.id)]
        return self._tasks_reply('🧩 Подзадачи #%s %s:' % (task.id, task.name),
                                 subtasks[:LIST_LIMIT], len(subtasks))

    def _cmd_checklist(self, session, arg):
        return self._checklist_reply(self._current_task(session))

    def _cmd_check_add(self, session, arg):
        if not arg:
            raise BotError('Укажите текст пункта: «чек Позвонить клиенту».')
        task = self._current_task(session)
        names = [line.strip(' -•\t') for line in arg.split(';') if line.strip(' -•\t')]
        last_seq = max(task.checklist_ids.mapped('sequence') or [0])
        self.env['project.task.checklist'].create([{
            'task_id': task.id, 'name': name, 'sequence': last_seq + i,
        } for i, name in enumerate(names, 1)])
        return self._checklist_reply(task)

    def _set_items_state(self, session, arg, state):
        task = self._current_task(session)
        items = self._checklist_items(task, arg)
        items.write({'state': state})
        return [_text('Пункт(ы) %s: %s.' % (', '.join(items.mapped('name')), CHECKLIST_LABELS_RU[state].lower()))] \
            + self._checklist_reply(task)

    def _cmd_done(self, session, arg):
        if not arg:
            return self._cmd_status(session, 'готово')
        return self._set_items_state(session, arg, 'done')

    def _cmd_check_progress(self, session, arg):
        if not arg:
            return self._cmd_status(session, 'в работе')
        return self._set_items_state(session, arg, 'in_progress')

    def _cmd_check_todo(self, session, arg):
        return self._set_items_state(session, arg, 'todo')

    def _cmd_check_cancel(self, session, arg):
        return self._set_items_state(session, arg, 'cancelled')

    def _cmd_check_delete(self, session, arg):
        task = self._current_task(session)
        items = self._checklist_items(task, arg)
        names = ', '.join(items.mapped('name'))
        items.unlink()
        return [_text('🗑 Удалено: %s' % names)] + self._checklist_reply(task)

    def _cmd_remind(self, session, arg):
        task = self._current_task(session)
        parts = (arg or '').split(None, 1)
        if len(parts) == 2 and parts[0].isdigit() and int(parts[0]) <= 1000:
            item = self._checklist_items(task, parts[0])
            when = self._parse_datetime(parts[1])
            item.write({'reminder_datetime': when})
            if not item.user_id:
                item.user_id = self.env.user
            return [_text('⏰ Напомню про «%s» %s.' % (item.name, self._fmt_dt(when)))]
        when = self._parse_datetime(arg)
        task.write({'wa_reminder_datetime': when})
        return [_text('⏰ Напомню исполнителям задачи #%s %s.' % (task.id, self._fmt_dt(when)))]

    def _cmd_deadline(self, session, arg):
        task = self._current_task(session)
        if not arg:
            raise BotError('Укажите срок: «срок 25.12 18:00».')
        when = self._parse_datetime(arg)
        task.write({'date_deadline': when})
        return [_text('📅 Срок задачи #%s: %s.' % (task.id, self._fmt_dt(when)))]

    def _project_stages(self, task):
        if not task.project_id:
            raise BotError('Задача без проекта: этапы недоступны.')
        return task.project_id.type_ids.sorted(lambda s: (s.sequence, s.id))

    def _cmd_stages(self, session, arg):
        task = self._current_task(session)
        stages = self._project_stages(task)
        if not stages:
            raise BotError('В проекте нет этапов.')
        lines = ['📊 Этапы проекта «%s» (текущий: %s):' % (task.project_id.name, task.stage_id.name or '—'), '']
        lines += ['%s. %s%s' % (i, s.name, ' ◀️' if s == task.stage_id else '') for i, s in enumerate(stages, 1)]
        lines.append('\nПеревести: «этап <номер>».')
        rows = [('stage:%s:%s' % (task.id, s.id), s.name, 'Текущий' if s == task.stage_id else '')
                for s in stages[:LIST_LIMIT]]
        return [_list('\n'.join(lines), 'Этапы', 'Этапы', rows)]

    def _cmd_stage(self, session, arg):
        if not arg:
            return self._cmd_stages(session, arg)
        task = self._current_task(session)
        stages = self._project_stages(task)
        stage = self.env['project.task.type']
        if arg.isdigit() and 1 <= int(arg) <= len(stages):
            stage = stages[int(arg) - 1]
        else:
            stage = stages.filtered(lambda s: s.name.lower() == arg.lower()) \
                or stages.filtered(lambda s: arg.lower() in s.name.lower())
        if len(stage) != 1:
            raise BotError('Этап «%s» не найден. Список: «этапы».' % arg)
        return self._set_stage(session, stage)

    def _set_stage(self, session, stage):
        task = self._current_task(session)
        if stage not in self._project_stages(task):
            raise BotError('Этап не относится к проекту задачи.')
        task.write({'stage_id': stage.id})
        return [_text('📊 Задача #%s переведена на этап «%s».' % (task.id, stage.name))] + self._task_card(task)

    def _cmd_status(self, session, arg):
        task = self._current_task(session)
        if not arg:
            lines = ['🔁 Статус задачи #%s: %s' % (task.id, TASK_STATE_LABELS_RU.get(task.state, task.state)),
                     '', 'Изменить: «статус готово | в работе | изменения | одобрено | отменено».']
            rows = [('state:%s:%s' % (task.id, code), TASK_STATE_LABELS_RU[code], '')
                    for code in TASK_STATE_WORDS if code != task.state]
            return [_list('\n'.join(lines), 'Статус', 'Статусы', rows)]
        word = arg.strip().lower()
        for code, words in TASK_STATE_WORDS.items():
            if word in words:
                return self._set_task_state(session, code)
        raise BotError('Неизвестный статус «%s». Доступно: готово, в работе, изменения, одобрено, отменено.' % arg)

    def _set_task_state(self, session, code):
        if code not in TASK_STATE_WORDS:
            raise BotError('Неизвестный статус.')
        task = self._current_task(session)
        task.write({'state': code})
        return [_text('🔁 Статус задачи #%s: %s.' % (task.id, TASK_STATE_LABELS_RU[code]))]

    def _cmd_comment(self, session, arg):
        if not arg:
            raise BotError('Укажите текст: «коммент Клиент подтвердил».')
        task = self._current_task(session)
        task.message_post(body=arg, message_type='comment', subtype_xmlid='mail.mt_comment')
        return [_text('💬 Комментарий добавлен к задаче #%s.' % task.id)]

    def _cmd_back(self, session, arg):
        task = session.task_id
        if task and task.parent_id:
            return self._cmd_task(session, str(task.parent_id.id))
        if session.project_id:
            return self._cmd_project(session, str(session.project_id.id))
        return self._cmd_menu(session, '')
