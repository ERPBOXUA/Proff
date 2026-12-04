# -*- coding: utf-8 -*-
from odoo import api, fields, models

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
        """Task title and project; call on a record with the recipient's language."""
        self.ensure_one()
        header = '#%s "%s"' % (self.id, self.name)
        if self.project_id:
            header += '\n' + self.env._('Project: %s', self.project_id.name)
        return header

    def _wa_notify(self, users, build_text):
        """Queue a notification per user, built in the user's own language.

        ``build_text(task, user)`` receives the task in the recipient's
        language / timezone context.
        """
        self.ensure_one()
        # do not notify the author of the change about their own action
        users = (users - self.env.user).sudo()
        Api = self.env['wa.task.api']
        for user in users:
            task = self.with_context(lang=user.lang or self.env.lang, tz=user.tz)
            Api.enqueue_notification(user, build_text(task, user), task=self)

    def _wa_notify_assigned(self, users):
        author = self.env.user.name

        def build(task, user):
            _ = task.env._
            lines = [_('📌 A task was assigned to you: %s', task._wa_task_header())]
            if task.parent_id:
                lines.append(_('Parent task: #%(id)s "%(name)s"', id=task.parent_id.id, name=task.parent_id.name))
            if task.date_deadline:
                lines.append(_('Deadline: %s', task.env['wa.task.bot']._fmt_dt(task.date_deadline, user)))
            lines.append(_('Assigned by: %s', author))
            lines.append('\n' + _('Reply "task %s" to open the task.', task.id))
            return '\n'.join(lines)

        for task in self:
            task._wa_notify(users, build)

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
        author = self.env.user.name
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
            stage_changed = old['stage'] is not None and old['stage'] != task.stage_id
            state_changed = old['state'] is not None and old['state'] != task.state
            if not (stage_changed or state_changed):
                continue

            def build(t, user, old=old, stage_changed=stage_changed, state_changed=state_changed):
                _ = t.env._
                Bot = t.env['wa.task.bot']
                lines = [_('🔄 Task %s', t._wa_task_header())]
                if stage_changed:
                    # re-read stage names in the recipient's language
                    old_stage = old['stage'].with_context(lang=t.env.lang)
                    lines.append(_('Stage: %(old)s → %(new)s', old=old_stage.name or '—', new=t.stage_id.name or '—'))
                if state_changed:
                    lines.append(_('Status: %(old)s → %(new)s', old=Bot._task_state_label(old['state']),
                                   new=Bot._task_state_label(t.state)))
                lines.append(_('Changed by: %s', author))
                return '\n'.join(lines)

            recipients = task.user_ids | old['users'] if old['users'] is not None else task.user_ids
            task._wa_notify(recipients, build)

    @api.model
    def _cron_wa_send_task_reminders(self):
        now = fields.Datetime.now()
        tasks = self.sudo().search([
            ('wa_reminder_datetime', '<=', now),
            ('wa_reminder_sent', '=', False),
            ('state', 'not in', ('1_done', '1_canceled')),
        ], limit=500)
        Api = self.env['wa.task.api']
        for task in tasks:
            for user in task.user_ids:
                Api.enqueue_notification(user, task._wa_reminder_text(user), task=task)
        tasks.with_context(wa_task_no_notify=True).write({'wa_reminder_sent': True})
        return True

    def _wa_reminder_text(self, user):
        task = self.with_context(lang=user.lang, tz=user.tz)
        _ = task.env._
        Bot = task.env['wa.task.bot']
        lines = [_('⏰ Task reminder: %s', task._wa_task_header())]
        lines.append(_('Stage: %(stage)s | Status: %(state)s',
                       stage=task.stage_id.name or '—', state=Bot._task_state_label(task.state)))
        if task.date_deadline:
            lines.append(_('Deadline: %s', Bot._fmt_dt(task.date_deadline, user)))
        if task.checklist_count:
            lines.append(_('Checklist: %(done)s/%(total)s', done=task.checklist_done_count,
                           total=task.checklist_count))
        lines.append('\n' + _('Reply "task %s" to open the task.', task.id))
        return '\n'.join(lines)
