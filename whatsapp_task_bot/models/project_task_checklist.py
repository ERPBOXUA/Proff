# -*- coding: utf-8 -*-
from odoo import api, fields, models

CHECKLIST_STATES = [
    ('todo', 'To Do'),
    ('in_progress', 'In Progress'),
    ('done', 'Done'),
    ('cancelled', 'Cancelled'),
]
CHECKLIST_ICONS = {'todo': '⬜', 'in_progress': '🔄', 'done': '✅', 'cancelled': '❌'}
CHECKLIST_LABELS_RU = {
    'todo': 'К выполнению',
    'in_progress': 'В работе',
    'done': 'Выполнено',
    'cancelled': 'Отменено',
}


class ProjectTaskChecklist(models.Model):
    _name = 'project.task.checklist'
    _description = 'Task checklist item'
    _order = 'sequence, id'

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    task_id = fields.Many2one(
        'project.task', string='Task', required=True, ondelete='cascade', index=True)
    project_id = fields.Many2one(
        related='task_id.project_id', store=True, string='Project', index=True)
    state = fields.Selection(CHECKLIST_STATES, default='todo', required=True, index=True)
    user_id = fields.Many2one(
        'res.users', string='Responsible', default=lambda self: self.env.user,
        domain="[('share', '=', False)]")
    deadline = fields.Datetime()
    reminder_datetime = fields.Datetime(
        string='Reminder', help='A WhatsApp reminder is sent to the responsible user at this time.')
    reminder_sent = fields.Boolean(copy=False, readonly=True)
    done_date = fields.Datetime(copy=False, readonly=True)
    done_user_id = fields.Many2one('res.users', string='Done by', copy=False, readonly=True)
    is_overdue = fields.Boolean(compute='_compute_is_overdue')

    @api.depends('deadline', 'state')
    def _compute_is_overdue(self):
        now = fields.Datetime.now()
        for item in self:
            item.is_overdue = bool(item.deadline) and item.deadline < now \
                and item.state not in ('done', 'cancelled')

    def _prepare_state_vals(self, vals):
        if 'reminder_datetime' in vals:
            vals['reminder_sent'] = False
        if vals.get('state') == 'done':
            vals.setdefault('done_date', fields.Datetime.now())
            vals.setdefault('done_user_id', self.env.uid)
        elif 'state' in vals:
            vals.update({'done_date': False, 'done_user_id': False})
        return vals

    @api.model_create_multi
    def create(self, vals_list):
        vals_list = [self._prepare_state_vals(dict(vals)) for vals in vals_list]
        items = super().create(vals_list)
        items.task_id.check_access('write')
        return items

    def write(self, vals):
        self.task_id.check_access('write')
        return super().write(self._prepare_state_vals(dict(vals)))

    def unlink(self):
        self.task_id.check_access('write')
        return super().unlink()

    def _set_state(self, state):
        self.write({'state': state})
        return True

    def action_set_todo(self):
        return self._set_state('todo')

    def action_set_in_progress(self):
        return self._set_state('in_progress')

    def action_set_done(self):
        return self._set_state('done')

    def action_set_cancelled(self):
        return self._set_state('cancelled')

    def _wa_line(self, index=None, with_reminder=True):
        self.ensure_one()
        prefix = '%s. ' % index if index is not None else ''
        line = '%s%s %s' % (prefix, CHECKLIST_ICONS[self.state], self.name)
        extra = []
        if self.user_id and self.user_id != self.env.user:
            extra.append(self.user_id.name)
        if self.deadline:
            extra.append('до %s' % self.env['wa.task.bot']._fmt_dt(self.deadline))
        if with_reminder and self.reminder_datetime and not self.reminder_sent \
                and self.state not in ('done', 'cancelled'):
            extra.append('⏰ %s' % self.env['wa.task.bot']._fmt_dt(self.reminder_datetime))
        if extra:
            line += ' (%s)' % ', '.join(extra)
        return line

    @api.model
    def _cron_send_reminders(self):
        now = fields.Datetime.now()
        Api = self.env['wa.task.api']
        items = self.sudo().search([
            ('reminder_datetime', '<=', now),
            ('reminder_sent', '=', False),
            ('state', 'not in', ('done', 'cancelled')),
        ], limit=500)
        for item in items:
            recipients = item.user_id or item.task_id.user_ids
            task = item.task_id
            text = '⏰ Напоминание по чек-листу\n%s\nЗадача #%s «%s»%s\nСтатус пункта: %s\n\n' \
                   'Ответьте «задача %s», чтобы открыть задачу.' % (
                       item.name, task.id, task.name,
                       ' (%s)' % task.project_id.name if task.project_id else '',
                       CHECKLIST_LABELS_RU[item.state], task.id)
            Api.enqueue_notification(recipients, text, task=task)
        items.write({'reminder_sent': True})
        self.env['project.task']._cron_wa_send_task_reminders()
        return True
