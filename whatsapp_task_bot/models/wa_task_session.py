# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import fields, models

SERVICE_WINDOW = timedelta(hours=24)


class WaTaskSession(models.Model):
    """Dialog context of a WhatsApp user: selected project / task."""
    _name = 'wa.task.session'
    _description = 'WhatsApp task bot session'

    user_id = fields.Many2one('res.users', required=True, ondelete='cascade', index=True)
    project_id = fields.Many2one('project.project', ondelete='set null')
    task_id = fields.Many2one('project.task', ondelete='set null')
    last_inbound = fields.Datetime(string='Last message from user')

    _user_uniq = models.Constraint(
        'UNIQUE(user_id)',
        'Only one WhatsApp session per user.',
    )

    def _get_for_user(self, user):
        session = self.sudo().search([('user_id', '=', user.id)], limit=1)
        return session or self.sudo().create({'user_id': user.id})

    def _in_service_window(self):
        self.ensure_one()
        return bool(self.last_inbound) and fields.Datetime.now() - self.last_inbound < SERVICE_WINDOW
