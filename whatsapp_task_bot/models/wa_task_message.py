# -*- coding: utf-8 -*-
from odoo import fields, models


class WaTaskMessage(models.Model):
    _name = 'wa.task.message'
    _description = 'WhatsApp task bot message'
    _order = 'id desc'
    _rec_name = 'body'

    direction = fields.Selection(
        [('in', 'Incoming'), ('out', 'Outgoing')], required=True, index=True)
    phone = fields.Char(required=True, index=True)
    user_id = fields.Many2one('res.users', string='User', index=True, ondelete='set null')
    task_id = fields.Many2one('project.task', string='Task', index=True, ondelete='set null')
    message_type = fields.Selection([
        ('text', 'Text'),
        ('interactive', 'Interactive'),
        ('template', 'Template'),
        ('notification', 'Notification'),
        ('other', 'Other'),
    ], default='text', required=True)
    body = fields.Text()
    payload = fields.Text(help='Raw JSON sent to / received from WhatsApp.')
    state = fields.Selection([
        ('queued', 'Queued'),
        ('sent', 'Sent'),
        ('delivered', 'Delivered'),
        ('read', 'Read'),
        ('failed', 'Failed'),
        ('received', 'Received'),
    ], default='queued', required=True, index=True)
    wa_message_id = fields.Char(string='WhatsApp message ID', index=True, copy=False)
    error = fields.Text()
    attempts = fields.Integer(default=0)

    def action_retry(self):
        self.filtered(lambda m: m.direction == 'out' and m.state == 'failed').write(
            {'state': 'queued', 'error': False, 'attempts': 0})
        self.env.ref('whatsapp_task_bot.ir_cron_wa_task_send_queue')._trigger()
