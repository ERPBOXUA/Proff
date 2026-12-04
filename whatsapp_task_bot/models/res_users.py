# -*- coding: utf-8 -*-
import re

from odoo import api, fields, models


def normalize_phone(phone):
    """WhatsApp sends numbers as digits only in international format."""
    return re.sub(r'\D', '', phone or '') or False


class ResUsers(models.Model):
    _inherit = 'res.users'

    wa_task_phone = fields.Char(
        string='WhatsApp number',
        help='International format, e.g. +380 67 123 45 67. Messages from this number '
             'are processed by the WhatsApp task bot on behalf of this user.')
    wa_task_phone_normalized = fields.Char(
        compute='_compute_wa_task_phone_normalized', store=True, index=True)
    wa_task_notify = fields.Boolean(
        string='WhatsApp notifications', default=True,
        help='Send task notifications and reminders to this user in WhatsApp.')

    _sql_constraints = [
        ('wa_task_phone_uniq', 'unique(wa_task_phone_normalized)',
         'This WhatsApp number is already linked to another user.'),
    ]

    @api.depends('wa_task_phone')
    def _compute_wa_task_phone_normalized(self):
        for user in self:
            user.wa_task_phone_normalized = normalize_phone(user.wa_task_phone)

    @api.model
    def _wa_task_find_by_phone(self, phone):
        phone = normalize_phone(phone)
        if not phone:
            return self.browse()
        return self.sudo().search([('wa_task_phone_normalized', '=', phone)], limit=1)
