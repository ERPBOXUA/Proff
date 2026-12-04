# -*- coding: utf-8 -*-
from odoo import api, fields, models

TASK_STATE_LABELS_RU = {
    '01_in_progress': 'В работе',
    '02_changes_requested': 'Требуются изменения',
    '03_approved': 'Одобрено',
    '04_waiting_normal': 'Ожидание',
    '1_done': 'Выполнено',
    '1_canceled': 'Отменено',
}


class ProjectTask(models.Model):
    _inherit = 'project.task'

    checklist_ids = fields.One2many('project.task.checklist', 'task_id', string='Checklist')
    checklist_count = fields.Integer(compute='_compute_checklist_stats', store=True)
    checklist_done_count = fields.Integer(compute='_compute_checklist_stats', store=True)
    checklist_progress = fields.Float(
        string='Checklist progress', compute='_compute_checklist_stats', store=True, aggregator='avg')
    wa_reminder_datetime = fields.Datetime(
        string='WhatsApp reminder', copy=False,
        help='A WhatsApp reminder is sent to the assignees at this time.')
    wa_reminder_sent = fields.Boolean(copy=False, readonly=True)

    @api.depends('checklist_ids.state')
    def _compute_checklist_stats(self):
        for task in self:
            items = task.checklist_ids.filtered(lambda i: i.state != 'cancelled')
            done = len(items.filtered(lambda i: i.state == 'done'))
            task.checklist_count = len(items)
            task.checklist_done_count = done
            task.checklist_progress = 100.0 * done / len(items) if items else 0.0

    # ------------------------------------------------------------------
    # WhatsApp notifications
    # ------------------------------------------------------------------
    def _wa_notify_enabled(self, key):
        if self.env.context.get('wa_task_no_notify'):
            return False
        return bool(self.env['ir.config_parameter'].sudo().get_param('wa_task_bot.%s' % key))

    def _wa_task_header(self):
        self.ensure_one()
        header = '#%s «%s»' % (self.id, self.name)
        if self.project_id:
            header += '\nПроект: %s' % self.project_id.name
        return header

    def _wa_notify(self, users, text):
        # do not notify the author of the change about their own action
        users = (users - self.env.user).sudo()
        if users:
            self.env['wa.task.api'].enqueue_notification(users, text, task=self)

    def _wa_notify_assigned(self, users):
        for task in self:
            lines = ['📌 Вам назначена задача %s' % task._wa_task_header()]
            if task.parent_id:
                lines.append('Родительская задача: #%s «%s»' % (task.parent_id.id, task.parent_id.name))
            if task.date_deadline:
                lines.append('Срок: %s' % self.env['wa.task.bot']._fmt_dt(task.date_deadline, users[:1]))
            lines.append('Назначил: %s' % self.env.user.name)
            lines.append('\nОтветьте «задача %s», чтобы открыть задачу.' % task.id)
            task._wa_notify(users, '\n'.join(lines))

    def _wa_tracking_snapshot(self, vals):
        snapshot = {}
        for task in self:
            snapshot[task.id] = {
                'users': task.user_ids if 'user_ids' in vals else None,
                'stage': task.stage_id if 'stage_id' in vals else None,
                'state': task.state if 'state' in vals else None,
            }
        return snapshot

    @api.model_create_multi
    def create(self, vals_list):
        tasks = super().create(vals_list)
        if tasks._wa_notify_enabled('notify_assign'):
            for task in tasks:
                if task.user_ids:
                    task._wa_notify_assigned(task.user_ids)
        return tasks

    def write(self, vals):
        if 'wa_reminder_datetime' in vals:
            vals = dict(vals, wa_reminder_sent=False)
        tracked = {'user_ids', 'stage_id', 'state'}
        snapshot = self._wa_tracking_snapshot(vals) if tracked & set(vals) else {}
        res = super().write(vals)
        if snapshot:
            self._wa_after_write(snapshot)
        return res

    def _wa_after_write(self, snapshot):
        notify_assign = self._wa_notify_enabled('notify_assign')
        notify_stage = self._wa_notify_enabled('notify_stage')
        for task in self:
            old = snapshot.get(task.id)
            if not old:
                continue
            if notify_assign and old['users'] is not None:
                new_users = task.user_ids - old['users']
                if new_users:
                    task._wa_notify_assigned(new_users)
            if not notify_stage:
                continue
            changes = []
            if old['stage'] is not None and old['stage'] != task.stage_id:
                changes.append('Этап: %s → %s' % (old['stage'].name or '—', task.stage_id.name or '—'))
            if old['state'] is not None and old['state'] != task.state:
                changes.append('Статус: %s → %s' % (
                    TASK_STATE_LABELS_RU.get(old['state'], old['state']),
                    TASK_STATE_LABELS_RU.get(task.state, task.state)))
            if changes:
                text = '🔄 Задача %s\n%s\nИзменил: %s' % (
                    task._wa_task_header(), '\n'.join(changes), self.env.user.name)
                recipients = task.user_ids | old['users'] if old['users'] is not None else task.user_ids
                task._wa_notify(recipients, text)

    @api.model
    def _cron_wa_send_task_reminders(self):
        now = fields.Datetime.now()
        tasks = self.sudo().search([
            ('wa_reminder_datetime', '<=', now),
            ('wa_reminder_sent', '=', False),
            ('state', 'not in', ('1_done', '1_canceled')),
        ], limit=500)
        Api = self.env['wa.task.api']
        Bot = self.env['wa.task.bot']
        for task in tasks:
            for user in task.user_ids:
                lines = ['⏰ Напоминание по задаче %s' % task._wa_task_header()]
                lines.append('Этап: %s | Статус: %s' % (
                    task.stage_id.name or '—', TASK_STATE_LABELS_RU.get(task.state, task.state)))
                if task.date_deadline:
                    lines.append('Срок: %s' % Bot._fmt_dt(task.date_deadline, user))
                if task.checklist_count:
                    lines.append('Чек-лист: %s/%s' % (task.checklist_done_count, task.checklist_count))
                lines.append('\nОтветьте «задача %s», чтобы открыть задачу.' % task.id)
                Api.enqueue_notification(user, '\n'.join(lines), task=task)
        tasks.with_context(wa_task_no_notify=True).write({'wa_reminder_sent': True})
        return True
