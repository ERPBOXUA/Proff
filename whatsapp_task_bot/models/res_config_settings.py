# -*- coding: utf-8 -*-
from odoo import api, fields, models

WEBHOOK_ROUTE = '/wa_task_bot/webhook'


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    wa_task_api_version = fields.Char(
        string='Graph API version', config_parameter='wa_task_bot.api_version', default='v23.0')
    wa_task_phone_number_id = fields.Char(
        string='Phone Number ID', config_parameter='wa_task_bot.phone_number_id')
    wa_task_access_token = fields.Char(
        string='Access Token', config_parameter='wa_task_bot.access_token')
    wa_task_verify_token = fields.Char(
        string='Webhook Verify Token', config_parameter='wa_task_bot.verify_token')
    wa_task_app_secret = fields.Char(
        string='App Secret', config_parameter='wa_task_bot.app_secret')
    wa_task_template_name = fields.Char(
        string='Notification template',
        config_parameter='wa_task_bot.template_name',
        help='Approved WhatsApp template with exactly one body variable {{1}}. '
             'It is used for notifications and reminders when the user has not '
             'written to the bot during the last 24 hours (Meta customer service window).')
    wa_task_template_lang = fields.Char(
        string='Template language', config_parameter='wa_task_bot.template_lang', default='ru')
    wa_task_notify_assign = fields.Boolean(
        string='Notify on assignment', config_parameter='wa_task_bot.notify_assign')
    wa_task_notify_stage = fields.Boolean(
        string='Notify on stage / status change', config_parameter='wa_task_bot.notify_stage')
    wa_task_webhook_url = fields.Char(string='Webhook URL', compute='_compute_wa_task_webhook_url')

    @api.depends('company_id')
    def _compute_wa_task_webhook_url(self):
        base_url = self.env['ir.config_parameter'].sudo().get_param('web.base.url', '')
        for settings in self:
            settings.wa_task_webhook_url = base_url.rstrip('/') + WEBHOOK_ROUTE
