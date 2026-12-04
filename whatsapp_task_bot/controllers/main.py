# -*- coding: utf-8 -*-
import hashlib
import hmac
import json
import logging

from odoo import http
from odoo.http import request

_logger = logging.getLogger(__name__)


class WaTaskWebhook(http.Controller):

    @http.route('/wa_task_bot/webhook', type='http', auth='public', methods=['GET', 'POST'],
                csrf=False, save_session=False)
    def wa_task_webhook(self, **kwargs):
        ICP = request.env['ir.config_parameter'].sudo()
        if request.httprequest.method == 'GET':
            return self._verify_subscription(ICP, kwargs)

        raw = request.httprequest.get_data()
        secret = ICP.get_param('wa_task_bot.app_secret')
        if not secret:
            _logger.warning('WhatsApp task bot: App Secret is not configured, webhook call rejected.')
            return request.make_response('App secret not configured', status=403)
        signature = request.httprequest.headers.get('X-Hub-Signature-256', '')
        expected = 'sha256=' + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            _logger.warning('WhatsApp task bot: invalid webhook signature.')
            return request.make_response('Invalid signature', status=403)
        try:
            data = json.loads(raw or b'{}')
        except ValueError:
            return request.make_response('Invalid JSON', status=400)
        if data.get('object') == 'whatsapp_business_account':
            expected_phone_id = ICP.get_param('wa_task_bot.phone_number_id')
            if expected_phone_id:
                data = self._filter_phone_number(data, expected_phone_id)
            request.env['wa.task.bot'].sudo()._process_webhook(data)
        # Always 200 for valid calls, otherwise Meta keeps retrying.
        return request.make_response('OK', status=200)

    def _verify_subscription(self, ICP, kwargs):
        verify_token = ICP.get_param('wa_task_bot.verify_token')
        token = kwargs.get('hub.verify_token') or ''
        if kwargs.get('hub.mode') == 'subscribe' and verify_token \
                and hmac.compare_digest(token, verify_token):
            return request.make_response(kwargs.get('hub.challenge', ''),
                                         headers=[('Content-Type', 'text/plain')])
        return request.make_response('Forbidden', status=403)

    @staticmethod
    def _filter_phone_number(data, phone_number_id):
        """Ignore events of other phone numbers of the same WhatsApp Business account."""
        for entry in data.get('entry') or []:
            entry['changes'] = [
                change for change in entry.get('changes') or []
                if str(((change.get('value') or {}).get('metadata') or {}).get('phone_number_id'))
                == str(phone_number_id)
            ]
        return data
