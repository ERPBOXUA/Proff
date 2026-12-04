# -*- coding: utf-8 -*-
"""Conversation logic of the WhatsApp task bot.

Every command is executed with the Odoo user linked to the sender's
WhatsApp number (``with_user``), so the usual access rights and record
rules of the Project app apply. Replies are translated into the language
of that user (English source, Ukrainian and Russian translations in i18n/).
"""
import json
import logging
import re
from datetime import datetime, time, timedelta

import pytz

from odoo import api, fields, models
from odoo.exceptions import AccessError, MissingError, UserError, ValidationError
from odoo.tools import LazyTranslate

_lt = LazyTranslate(__name__)
_logger = logging.getLogger(__name__)

CLOSED_TASK_STATES = ('1_done', '1_canceled')
LIST_LIMIT = 10
DEFAULT_TIME = time(9, 0)

# Task statuses that can be set from WhatsApp (04_waiting_normal is computed)
TASK_STATE_WORDS = {
    '01_in_progress': ('in progress', 'progress', 'в работе', 'в роботі', 'в процесі', 'работа'),
    '02_changes_requested': ('changes', 'changes requested', 'изменения', 'доработка',
                             'зміни', 'потрібні зміни', 'доопрацювання'),
    '03_approved': ('approved', 'approve', 'одобрено', 'утверждено', 'схвалено', 'затверджено'),
    '1_done': ('done', 'готово', 'выполнено', 'сделано', 'виконано', 'зроблено'),
    '1_canceled': ('cancel', 'canceled', 'cancelled', 'отменено', 'отмена', 'скасовано', 'скасувати'),
}

HELP_TEXT = _lt("""🤖 *Task bot commands*

*Navigation*
• menu — main menu
• projects — list of projects
• project 5 — open project #5
• tasks — my open tasks
• task 12 (or #12) — open a task
• back — to the parent task / project

*Create*
• new <name> — task in the current project
• subtask <name> — subtask of the current task
• subtasks — list of subtasks
• comment <text> — comment on the task

*Checklist of the current task*
• checklist — show
• check <text> (or + <text>) — add an item (several: separate with ;)
• done 1 3 — mark items as done
• progress 2 / todo 2 / cancel 2 — change item status
• delete 2 — delete an item

*Statuses and dates*
• stages — project stages, stage 2 — move the task
• status done | in progress | changes | approved | cancel
• done — close the task
• deadline 25.12 18:00 — task deadline
• remind tomorrow 10:00 — task reminder
• remind 2 in 3h — reminder for checklist item 2

Dates: today, tomorrow, 25.12, 25.12.2026 14:30, 2026-12-25, in 30m / 2h / 3d.""")

# (alias phrases, handler) — the longest matching phrase wins.
# Aliases of all supported languages are always accepted.
COMMANDS = [
    (('menu', 'start', 'hi', 'hello', 'меню', 'старт', 'привет', 'привіт'), '_cmd_menu'),
    (('help', '?', 'commands', 'помощь', 'команды', 'допомога', 'команди'), '_cmd_help'),
    (('projects', 'проекты', 'проекти'), '_cmd_projects'),
    (('project', 'проект'), '_cmd_project'),
    (('tasks', 'my tasks', 'задачи', 'мои задачи', 'задачі', 'мої задачі', 'мої завдання'), '_cmd_my_tasks'),
    (('task', 'задача', 'задачу', 'завдання'), '_cmd_task'),
    (('new', 'new task', 'create', 'новая', 'новая задача', 'создать',
      'нова', 'нове', 'нова задача', 'нове завдання', 'створити'), '_cmd_new_task'),
    (('subtask', 'sub', 'подзадача', 'підзадача'), '_cmd_subtask'),
    (('subtasks', 'подзадачи', 'підзадачі'), '_cmd_subtasks'),
    (('checklist', 'чеклист', 'чек-лист', 'чек лист', 'чекліст', 'чек-ліст', 'список'), '_cmd_checklist'),
    (('check', 'add', '+', 'чек', 'пункт'), '_cmd_check_add'),
    (('done', 'сделано', 'выполнено', 'готово', 'виконано', 'зроблено'), '_cmd_done'),
    (('progress', 'in progress', 'в работе', 'начать', 'в роботі', 'почати'), '_cmd_check_progress'),
    (('todo', 'вернуть', 'повернути'), '_cmd_check_todo'),
    (('cancel', 'отмена', 'отменить', 'скасувати'), '_cmd_check_cancel'),
    (('delete', 'удалить', 'видалити'), '_cmd_check_delete'),
    (('remind', 'напомнить', 'напоминание', 'нагадати', 'нагадування'), '_cmd_remind'),
    (('deadline', 'срок', 'дедлайн', 'термін', 'строк'), '_cmd_deadline'),
    (('stages', 'этапы', 'етапи'), '_cmd_stages'),
    (('stage', 'этап', 'етап'), '_cmd_stage'),
    (('status', 'статус'), '_cmd_status'),
    (('comment', 'коммент', 'комментарий', 'коментар', 'коментувати'), '_cmd_comment'),
    (('back', 'назад'), '_cmd_back'),
]

DATE_WORDS = {
    0: ('today', 'сегодня', 'сьогодні'),
    1: ('tomorrow', 'завтра'),
    2: ('послезавтра', 'післязавтра'),
}
RELATIVE_RE = re.compile(
    r'^(?:через|in)\s*(\d+)\s*'
    r'(m|min|mins|minutes?|м|мин|минут[уы]?|хв|хвилин[уи]?'
    r'|h|hrs?|hours?|ч|час|часа|часов|год|годин[уи]?'
    r'|d|days?|д|дн|дня|дней|день|днів|дні)\.?$')


def _text(body):
    return {'type': 'text', 'body': body}


def _buttons(body, buttons):
    """buttons: {reply_id: title} (a dict keeps the translation extractor happy)"""
    return {'type': 'buttons', 'body': body, 'buttons': list(buttons.items())}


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
            unknown = self.with_context(lang=self._default_lang())
            Api.send_reply(phone, _text(unknown.env._(
                'This WhatsApp number is not linked to an Odoo user. Ask your administrator '
                'to set the number in your user form ("WhatsApp" tab).')))
            return
        session = self.env['wa.task.session']._get_for_user(user)
        session.last_inbound = fields.Datetime.now()

        bot = self.with_user(user).with_context(tz=user.tz or 'UTC', lang=user.lang or self._default_lang())
        if not text and not reply_id:
            Api.send_reply(phone, _text(bot.env._(
                'I only understand text messages and buttons. Send "menu".')), user)
            return
        try:
            with self.env.cr.savepoint():
                replies = bot._dispatch(session, text or '', reply_id)
        except (UserError, AccessError, ValidationError, MissingError) as e:
            replies = [_text('⚠️ %s' % (e.args[0] if e.args else e))]
        task = session.task_id
        for reply in replies:
            Api.send_reply(phone, reply, user=user, task=task)

    @api.model
    def _default_lang(self):
        return self.env.company.partner_id.lang or self.env['res.lang']._get_data(code='en_US').code or 'en_US'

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
        return [_text(self.env._(
            'Unknown command "%(text)s". Send "help" for the list of commands or "menu".',
            text=text if len(text) < 60 else text[:60] + '…'))]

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
            return self._set_task_state(session, '1_done')
        if action == 'stage' and len(args) == 2:
            self._open_task(session, args[0])
            return self._set_stage(session, self.env['project.task.type'].browse(int(args[1])))
        if action == 'state' and len(args) == 2:
            self._open_task(session, args[0])
            return self._set_task_state(session, args[1])
        if action == 'ci' and len(args) == 2:
            item = self.env['project.task.checklist'].browse(int(args[0])).exists()
            if not item:
                raise BotError(self.env._('Checklist item not found.'))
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
    def _task_state_label(self, state):
        labels = dict(self.env['project.task']._fields['state']._description_selection(self.env))
        return labels.get(state, state)

    @api.model
    def _checklist_state_label(self, state):
        labels = dict(self.env['project.task.checklist']._fields['state']._description_selection(self.env))
        return labels.get(state, state)

    @api.model
    def _parse_datetime(self, text, now=None):
        """Parse a human date/time in the user's timezone; return naive UTC datetime."""
        _ = self.env._
        tz = self._user_tz()
        now_utc = now or fields.Datetime.now()
        now_local = pytz.utc.localize(now_utc).astimezone(tz).replace(tzinfo=None)
        raw = (text or '').strip().lower()
        if not raw:
            raise BotError(_('Specify a date, for example: tomorrow 10:00, 25.12 14:30, in 2h.'))

        rel = RELATIVE_RE.match(raw)
        if rel:
            amount, unit = int(rel.group(1)), rel.group(2)
            if unit[0] in 'mмх':
                delta = timedelta(minutes=amount)
            elif unit[0] in 'hчг':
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
                raise BotError(_('Invalid time: %s', time_match.group(0).strip()))
            at = time(hour, minute)
            date_part = raw[:time_match.start()].strip()

        today = now_local.date()
        day = today if not date_part else None
        for offset, words in DATE_WORDS.items():
            if date_part in words:
                day = today + timedelta(days=offset)
        if not day:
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
                raise BotError(_('Cannot read the date "%s". Examples: tomorrow 10:00, '
                                 '25.12 14:30, 2026-12-25, in 2h.', text.strip()))
        local_dt = tz.localize(datetime.combine(day, at))
        return local_dt.astimezone(pytz.utc).replace(tzinfo=None)

    def _open_task(self, session, arg):
        arg = (arg or '').strip().lstrip('#')
        if not arg.isdigit():
            raise BotError(self.env._('Specify the task number, for example: task 5'))
        task = self.env['project.task'].browse(int(arg)).exists()
        if not task:
            raise BotError(self.env._('Task #%s not found.', arg))
        task.check_access('read')
        session.write({'task_id': task.id, 'project_id': task.project_id.id or session.project_id.id})
        return task

    def _current_task(self, session):
        task = session.task_id.with_env(self.env).exists()
        if not task:
            raise BotError(self.env._('Open a task first: "task <number>" or "tasks".'))
        task.check_access('read')
        return task

    def _current_project(self, session):
        project = session.project_id.with_env(self.env).exists()
        if not project:
            raise BotError(self.env._('Select a project first: "projects".'))
        project.check_access('read')
        return project

    def _checklist_items(self, task, numbers_arg):
        _ = self.env._
        items = task.checklist_ids
        if not items:
            raise BotError(_('The checklist is empty. Add an item: "check <text>".'))
        numbers = re.findall(r'\d+', numbers_arg or '')
        if not numbers:
            raise BotError(_('Specify the checklist item number, for example: done 2'))
        selected = self.env['project.task.checklist']
        for number in numbers:
            index = int(number)
            if not 1 <= index <= len(items):
                raise BotError(_('There is no item %(index)s. The checklist has %(count)s item(s).',
                                 index=index, count=len(items)))
            selected |= items[index - 1]
        return selected

    def _task_row(self, task):
        desc = [task.stage_id.name or '']
        if task.date_deadline:
            desc.append(self.env._('due %s', self._fmt_dt(task.date_deadline)))
        if task.project_id:
            desc.append(task.project_id.name)
        return ('task:%s' % task.id, '#%s %s' % (task.id, task.name), ' · '.join(filter(None, desc)))

    def _tasks_reply(self, body, tasks, total):
        _ = self.env._
        if not tasks:
            return [_buttons(body + '\n\n' + _('No open tasks.'),
                             {'projects': _('📁 Projects'), 'menu': _('🏠 Menu')})]
        lines = [body, '']
        lines += ['#%s %s' % (t.id, t.name) for t in tasks]
        if total > len(tasks):
            lines.append(_('… and %s more. Open a task with "task <number>".', total - len(tasks)))
        return [_list('\n'.join(lines), _('Tasks'), _('Tasks'), [self._task_row(t) for t in tasks])]

    def _task_card(self, task):
        _ = self.env._
        lines = ['📌 *#%s %s*' % (task.id, task.name)]
        if task.project_id:
            lines.append(_('Project: %s', task.project_id.name))
        if task.parent_id:
            lines.append(_('Parent task: #%(id)s %(name)s', id=task.parent_id.id, name=task.parent_id.name))
        lines.append(_('Stage: %(stage)s | Status: %(state)s',
                       stage=task.stage_id.name or '—', state=self._task_state_label(task.state)))
        if task.date_deadline:
            lines.append(_('Deadline: %s', self._fmt_dt(task.date_deadline)))
        if task.user_ids:
            lines.append(_('Assignees: %s', ', '.join(task.user_ids.mapped('name'))))
        if task.wa_reminder_datetime and not task.wa_reminder_sent:
            lines.append(_('⏰ Reminder: %s', self._fmt_dt(task.wa_reminder_datetime)))
        subtasks = task.child_ids
        if subtasks:
            lines.append('\n*%s*' % _('Subtasks (%s):', len(subtasks)))
            for sub in subtasks[:LIST_LIMIT]:
                mark = '✅' if sub.state in CLOSED_TASK_STATES else '▫️'
                lines.append('%s #%s %s — %s' % (mark, sub.id, sub.name, sub.stage_id.name or ''))
        items = task.checklist_ids
        if items:
            lines.append('\n*%s*' % _('Checklist (%(done)s/%(total)s, %(percent)s%%):',
                                       done=task.checklist_done_count, total=task.checklist_count,
                                       percent=int(task.checklist_progress)))
            lines += [item._wa_line(i) for i, item in enumerate(items, 1)]
        body = '\n'.join(lines)
        if task.state in CLOSED_TASK_STATES:
            buttons = {'stages': _('📊 Stages'), 'status': _('🔁 Status'), 'back': _('⬅️ Back')}
        else:
            buttons = {'task_done:%s' % task.id: _('✅ Done'), 'stages': _('📊 Stages'),
                       'status': _('🔁 Status')}
        hint = _('Commands: check <text>, done <no.>, subtask <name>, deadline <date>, remind <date>.')
        if len(body) + len(hint) + 2 > 1000:
            return [_text(body), _buttons(hint, buttons)]
        return [_buttons(body + '\n\n' + hint, buttons)]

    def _checklist_reply(self, task):
        _ = self.env._
        items = task.checklist_ids
        if not items:
            return [_text(_('The checklist of task #%s is empty.\nAdd an item: "check <text>" or "+ <text>".',
                            task.id))]
        header = _('☑️ Checklist #%(id)s %(name)s (%(done)s/%(total)s, %(percent)s%%)',
                   id=task.id, name=task.name, done=task.checklist_done_count,
                   total=task.checklist_count, percent=int(task.checklist_progress))
        lines = [header, ''] + [item._wa_line(i) for i, item in enumerate(items, 1)]
        lines.append('\n' + _('Mark: "done 1 2", status: "progress 3", reminder: "remind 1 tomorrow 10:00".'))
        open_items = [(i, item) for i, item in enumerate(items, 1) if item.state not in ('done', 'cancelled')]
        if not open_items:
            return [_text('\n'.join(lines))]
        rows = [('ci:%s:done' % item.id, '%s. %s' % (i, item.name), _('Mark as done'))
                for i, item in open_items[:LIST_LIMIT]]
        return [_list('\n'.join(lines), _('Mark done'), _('Open items'), rows)]

    # ------------------------------------------------------------------
    # Commands
    # ------------------------------------------------------------------
    def _cmd_menu(self, session, arg):
        _ = self.env._
        lines = [_('Hello, %s! 👋', self.env.user.name)]
        if session.project_id:
            lines.append(_('Current project: %s', session.project_id.name))
        if session.task_id:
            lines.append(_('Current task: #%(id)s %(name)s', id=session.task_id.id, name=session.task_id.name))
        lines.append('\n' + _('Choose an action or send "help".'))
        return [_buttons('\n'.join(lines), {
            'projects': _('📁 Projects'), 'tasks': _('📋 My tasks'), 'help': _('❓ Commands')})]

    def _cmd_help(self, session, arg):
        return [_text(self.env._(HELP_TEXT))]

    def _cmd_projects(self, session, arg):
        _ = self.env._
        if arg:
            return self._cmd_project(session, arg)
        Project = self.env['project.project']
        domain = [('active', '=', True)]
        total = Project.search_count(domain)
        projects = Project.search(domain, order='sequence, name, id', limit=LIST_LIMIT)
        if not projects:
            return [_text(_('No projects available.'))]
        lines = [_('📁 Projects (%s):', total), '']
        lines += ['%s. %s' % (p.id, p.name) for p in projects]
        if total > len(projects):
            lines.append(_('… and %s more. Open a project with "project <number>".', total - len(projects)))
        rows = [('project:%s' % p.id, p.name, _('No. %(id)s · tasks: %(count)s', id=p.id, count=p.task_count))
                for p in projects]
        return [_list('\n'.join(lines), _('Projects'), _('Projects'), rows)]

    def _cmd_project(self, session, arg):
        _ = self.env._
        if not arg and session.project_id:
            project = self._current_project(session)
        else:
            arg = (arg or '').strip().lstrip('#')
            if not arg.isdigit():
                raise BotError(_('Specify the project number, for example: project 5'))
            project = self.env['project.project'].browse(int(arg)).exists()
            if not project:
                raise BotError(_('Project #%s not found.', arg))
            project.check_access('read')
        session.write({'project_id': project.id, 'task_id': False})
        Task = self.env['project.task']
        domain = [('project_id', '=', project.id), ('parent_id', '=', False),
                  ('state', 'not in', CLOSED_TASK_STATES)]
        total = Task.search_count(domain)
        tasks = Task.search(domain, order='priority desc, date_deadline asc, id desc', limit=LIST_LIMIT)
        body = '📁 *%s*\n%s' % (project.name, _('Open tasks: %s\nCreate a task: "new <name>".', total))
        return self._tasks_reply(body, tasks, total)

    def _cmd_my_tasks(self, session, arg):
        if arg:
            return self._cmd_task(session, arg)
        Task = self.env['project.task']
        domain = [('user_ids', 'in', self.env.uid), ('state', 'not in', CLOSED_TASK_STATES)]
        total = Task.search_count(domain)
        tasks = Task.search(domain, order='date_deadline asc, priority desc, id desc', limit=LIST_LIMIT)
        return self._tasks_reply(self.env._('📋 My open tasks: %s', total), tasks, total)

    def _cmd_task(self, session, arg):
        if not arg:
            if session.task_id:
                return self._task_card(self._current_task(session))
            return self._cmd_my_tasks(session, '')
        return self._task_card(self._open_task(session, arg))

    def _cmd_new_task(self, session, arg):
        _ = self.env._
        if not arg:
            raise BotError(_('Specify a name: "new Prepare the contract".'))
        project = self._current_project(session)
        task = self.env['project.task'].create({
            'name': arg,
            'project_id': project.id,
            'user_ids': [(4, self.env.uid)],
        })
        session.task_id = task
        return [_text(_('✅ Task #%(id)s created in project "%(project)s".', id=task.id, project=project.name))] \
            + self._task_card(task)

    def _cmd_subtask(self, session, arg):
        _ = self.env._
        if not arg:
            raise BotError(_('Specify a name: "subtask Approve the estimate".'))
        parent = self._current_task(session)
        task = self.env['project.task'].create({
            'name': arg,
            'parent_id': parent.id,
            'project_id': parent.project_id.id,
            'user_ids': [(4, self.env.uid)],
        })
        return [_text(_('✅ Subtask #%(id)s created for #%(parent_id)s "%(parent)s".\nOpen it: "task %(id)s".',
                        id=task.id, parent_id=parent.id, parent=parent.name))]

    def _cmd_subtasks(self, session, arg):
        _ = self.env._
        task = self._current_task(session)
        subtasks = task.child_ids
        if not subtasks:
            return [_text(_('Task #%s has no subtasks.\nCreate one: "subtask <name>".', task.id))]
        return self._tasks_reply(_('🧩 Subtasks of #%(id)s %(name)s:', id=task.id, name=task.name),
                                 subtasks[:LIST_LIMIT], len(subtasks))

    def _cmd_checklist(self, session, arg):
        return self._checklist_reply(self._current_task(session))

    def _cmd_check_add(self, session, arg):
        if not arg:
            raise BotError(self.env._('Specify the item text: "check Call the customer".'))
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
        return [_text(self.env._('%(items)s: %(state)s.', items=', '.join(items.mapped('name')),
                                 state=self._checklist_state_label(state)))] + self._checklist_reply(task)

    def _cmd_done(self, session, arg):
        if not arg:
            return self._set_task_state(session, '1_done')
        return self._set_items_state(session, arg, 'done')

    def _cmd_check_progress(self, session, arg):
        if not arg:
            return self._set_task_state(session, '01_in_progress')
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
        return [_text(self.env._('🗑 Deleted: %s', names))] + self._checklist_reply(task)

    def _cmd_remind(self, session, arg):
        _ = self.env._
        task = self._current_task(session)
        parts = (arg or '').split(None, 1)
        if len(parts) == 2 and parts[0].isdigit() and int(parts[0]) <= 1000:
            item = self._checklist_items(task, parts[0])
            when = self._parse_datetime(parts[1])
            item.write({'reminder_datetime': when})
            if not item.user_id:
                item.user_id = self.env.user
            return [_text(_('⏰ I will remind you about "%(item)s" on %(when)s.',
                            item=item.name, when=self._fmt_dt(when)))]
        when = self._parse_datetime(arg)
        task.write({'wa_reminder_datetime': when})
        return [_text(_('⏰ I will remind the assignees of task #%(id)s on %(when)s.',
                        id=task.id, when=self._fmt_dt(when)))]

    def _cmd_deadline(self, session, arg):
        _ = self.env._
        task = self._current_task(session)
        if not arg:
            raise BotError(_('Specify the deadline: "deadline 25.12 18:00".'))
        when = self._parse_datetime(arg)
        task.write({'date_deadline': when})
        return [_text(_('📅 Deadline of task #%(id)s: %(when)s.', id=task.id, when=self._fmt_dt(when)))]

    def _project_stages(self, task):
        if not task.project_id:
            raise BotError(self.env._('The task has no project: stages are not available.'))
        return task.project_id.type_ids.sorted(lambda s: (s.sequence, s.id))

    def _cmd_stages(self, session, arg):
        _ = self.env._
        task = self._current_task(session)
        stages = self._project_stages(task)
        if not stages:
            raise BotError(_('The project has no stages.'))
        lines = [_('📊 Stages of project "%(project)s" (current: %(stage)s):',
                   project=task.project_id.name, stage=task.stage_id.name or '—'), '']
        lines += ['%s. %s%s' % (i, s.name, ' ◀️' if s == task.stage_id else '') for i, s in enumerate(stages, 1)]
        lines.append('\n' + _('Move: "stage <number>".'))
        rows = [('stage:%s:%s' % (task.id, s.id), s.name, _('Current') if s == task.stage_id else '')
                for s in stages[:LIST_LIMIT]]
        return [_list('\n'.join(lines), _('Stages'), _('Stages'), rows)]

    def _cmd_stage(self, session, arg):
        if not arg:
            return self._cmd_stages(session, arg)
        task = self._current_task(session)
        stages = self._project_stages(task)
        if arg.isdigit() and 1 <= int(arg) <= len(stages):
            stage = stages[int(arg) - 1]
        else:
            stage = stages.filtered(lambda s: s.name.lower() == arg.lower()) \
                or stages.filtered(lambda s: arg.lower() in s.name.lower())
        if len(stage) != 1:
            raise BotError(self.env._('Stage "%s" not found. List: "stages".', arg))
        return self._set_stage(session, stage)

    def _set_stage(self, session, stage):
        task = self._current_task(session)
        if stage not in self._project_stages(task):
            raise BotError(self.env._('This stage does not belong to the task project.'))
        task.write({'stage_id': stage.id})
        return [_text(self.env._('📊 Task #%(id)s moved to stage "%(stage)s".', id=task.id, stage=stage.name))] \
            + self._task_card(task)

    def _cmd_status(self, session, arg):
        _ = self.env._
        task = self._current_task(session)
        if not arg:
            lines = [_('🔁 Status of task #%(id)s: %(state)s', id=task.id, state=self._task_state_label(task.state)),
                     '', _('Change: "status done | in progress | changes | approved | cancel".')]
            rows = [('state:%s:%s' % (task.id, code), self._task_state_label(code), '')
                    for code in TASK_STATE_WORDS if code != task.state]
            return [_list('\n'.join(lines), _('Status'), _('Statuses'), rows)]
        word = arg.strip().lower()
        for code, words in TASK_STATE_WORDS.items():
            if word in words:
                return self._set_task_state(session, code)
        raise BotError(_('Unknown status "%s". Available: done, in progress, changes, approved, cancel.', arg))

    def _set_task_state(self, session, code):
        if code not in TASK_STATE_WORDS:
            raise BotError(self.env._('Unknown status.'))
        task = self._current_task(session)
        task.write({'state': code})
        return [_text(self.env._('🔁 Status of task #%(id)s: %(state)s.',
                                 id=task.id, state=self._task_state_label(code)))]

    def _cmd_comment(self, session, arg):
        if not arg:
            raise BotError(self.env._('Specify the text: "comment The customer confirmed".'))
        task = self._current_task(session)
        task.message_post(body=arg, message_type='comment', subtype_xmlid='mail.mt_comment')
        return [_text(self.env._('💬 Comment added to task #%s.', task.id))]

    def _cmd_back(self, session, arg):
        task = session.task_id
        if task and task.parent_id:
            return self._cmd_task(session, str(task.parent_id.id))
        if session.project_id:
            return self._cmd_project(session, str(session.project_id.id))
        return self._cmd_menu(session, '')
