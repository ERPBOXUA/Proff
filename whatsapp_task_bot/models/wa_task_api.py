# -*- coding: utf-8 -*-
"""Thin client for the Meta WhatsApp Cloud API."""
import json
import logging

import requests

from odoo import api, models, modules

from .res_users import normalize_phone

_logger = logging.getLogger(__name__)

GRAPH_URL = 'https://graph.facebook.com'
TIMEOUT = 15
MAX_ATTEMPTS = 3

# Meta limits
TEXT_LIMIT = 4096
INTERACTIVE_BODY_LIMIT = 1024
BUTTON_TITLE_LIMIT = 20
ROW_TITLE_LIMIT = 24
ROW_DESC_LIMIT = 72
MAX_BUTTONS = 3
MAX_ROWS = 10


def shorten(text, limit):
    text = (text or '').strip()
    return text if len(text) <= limit else text[:limit - 1].rstrip() + '…'


class WaTaskApi(models.AbstractModel):
    _name = 'wa.task.api'
    _description = 'WhatsApp Cloud API client'

    # ------------------------------------------------------------------
    # Configuration
    # ------------------------------------------------------------------
    @api.model
    def _get_config(self):
        ICP = self.env['ir.config_parameter'].sudo()
        return {
            'api_version': ICP.get_param('wa_task_bot.api_version') or 'v23.0',
            'phone_number_id': ICP.get_param('wa_task_bot.phone_number_id'),
            'access_token': ICP.get_param('wa_task_bot.access_token'),
            'template_name': ICP.get_param('wa_task_bot.template_name'),
            'template_lang': ICP.get_param('wa_task_bot.template_lang') or 'ru',
        }

    # ------------------------------------------------------------------
    # Payload builders
    # ------------------------------------------------------------------
    @api.model
    def _payload_for_reply(self, phone, reply):
        """Build a Graph API payload from a bot reply dict.

        reply = {'type': 'text', 'body': str}
              | {'type': 'buttons', 'body': str, 'buttons': [(id, title), ...]}
              | {'type': 'list', 'body': str, 'button': str, 'section': str,
                 'rows': [(id, title, description), ...]}
        """
        payload = {
            'messaging_product': 'whatsapp',
            'recipient_type': 'individual',
            'to': normalize_phone(phone),
        }
        rtype = reply.get('type', 'text')
        if rtype == 'buttons' and reply.get('buttons'):
            payload.update({
                'type': 'interactive',
                'interactive': {
                    'type': 'button',
                    'body': {'text': shorten(reply['body'], INTERACTIVE_BODY_LIMIT)},
                    'action': {'buttons': [
                        {'type': 'reply', 'reply': {'id': bid, 'title': shorten(title, BUTTON_TITLE_LIMIT)}}
                        for bid, title in reply['buttons'][:MAX_BUTTONS]
                    ]},
                },
            })
        elif rtype == 'list' and reply.get('rows'):
            rows = []
            for row in reply['rows'][:MAX_ROWS]:
                rid, title = row[0], row[1]
                item = {'id': rid, 'title': shorten(title, ROW_TITLE_LIMIT)}
                if len(row) > 2 and row[2]:
                    item['description'] = shorten(row[2], ROW_DESC_LIMIT)
                rows.append(item)
            payload.update({
                'type': 'interactive',
                'interactive': {
                    'type': 'list',
                    'body': {'text': shorten(reply['body'], INTERACTIVE_BODY_LIMIT)},
                    'action': {
                        'button': shorten(reply.get('button') or 'Выбрать', BUTTON_TITLE_LIMIT),
                        'sections': [{
                            'title': shorten(reply.get('section') or 'Список', ROW_TITLE_LIMIT),
                            'rows': rows,
                        }],
                    },
                },
            })
        else:
            payload.update({
                'type': 'text',
                'text': {'preview_url': False, 'body': shorten(reply.get('body'), TEXT_LIMIT)},
            })
        return payload

    @api.model
    def _payload_for_template(self, phone, text, config):
        # Template parameters must not contain new lines / tabs / 4+ spaces.
        param = ' | '.join(line.strip() for line in (text or '').splitlines() if line.strip())
        return {
            'messaging_product': 'whatsapp',
            'to': normalize_phone(phone),
            'type': 'template',
            'template': {
                'name': config['template_name'],
                'language': {'code': config['template_lang']},
                'components': [{
                    'type': 'body',
                    'parameters': [{'type': 'text', 'text': shorten(param, 1000)}],
                }],
            },
        }

    # ------------------------------------------------------------------
    # Transport
    # ------------------------------------------------------------------
    @api.model
    def _post_payload(self, payload, config=None):
        """Send a payload. Returns (wa_message_id, error)."""
        config = config or self._get_config()
        if not config['phone_number_id'] or not config['access_token']:
            return False, 'WhatsApp Cloud API is not configured (Phone Number ID / Access Token).'
        url = '%s/%s/%s/messages' % (GRAPH_URL, config['api_version'], config['phone_number_id'])
        headers = {'Authorization': 'Bearer %s' % config['access_token']}
        try:
            response = requests.post(url, json=payload, headers=headers, timeout=TIMEOUT)
        except requests.RequestException as e:
            _logger.warning('WhatsApp send failed: %s', e)
            return False, str(e)
        try:
            data = response.json()
        except ValueError:
            data = {}
        if response.ok:
            messages = data.get('messages') or [{}]
            return messages[0].get('id') or True, False
        error = data.get('error') or {}
        message = error.get('message') or response.text or str(response.status_code)
        if error.get('error_data', {}).get('details'):
            message = '%s: %s' % (message, error['error_data']['details'])
        _logger.warning('WhatsApp API error %s: %s', response.status_code, message)
        return False, message

    @api.model
    def send_reply(self, phone, reply, user=None, task=None):
        """Send a bot reply immediately (inside the 24h window) and log it."""
        payload = self._payload_for_reply(phone, reply)
        wamid, error = self._post_payload(payload)
        return self.env['wa.task.message'].sudo().create({
            'direction': 'out',
            'phone': normalize_phone(phone),
            'user_id': user.id if user else False,
            'task_id': task.id if task else False,
            'message_type': 'text' if payload['type'] == 'text' else 'interactive',
            'body': reply.get('body'),
            'payload': json.dumps(payload, ensure_ascii=False),
            'state': 'failed' if error else 'sent',
            'wa_message_id': wamid if isinstance(wamid, str) else False,
            'error': error or False,
            'attempts': 1,
        })

    # ------------------------------------------------------------------
    # Notification queue
    # ------------------------------------------------------------------
    @api.model
    def enqueue_notification(self, users, text, task=None):
        """Queue a notification for users that have a WhatsApp number.

        Messages are sent by a cron after commit, so a rolled back
        transaction never produces a WhatsApp message.
        """
        users = users.filtered(lambda u: u.active and u.wa_task_notify and u.wa_task_phone_normalized)
        if not users:
            return self.env['wa.task.message']
        messages = self.env['wa.task.message'].sudo().create([{
            'direction': 'out',
            'phone': user.wa_task_phone_normalized,
            'user_id': user.id,
            'task_id': task.id if task else False,
            'message_type': 'notification',
            'body': text,
            'state': 'queued',
        } for user in users])
        cron = self.env.ref('whatsapp_task_bot.ir_cron_wa_task_send_queue', raise_if_not_found=False)
        if cron:
            cron.sudo()._trigger()
        return messages

    @api.model
    def _cron_send_queue(self, limit=200):
        config = self._get_config()
        Session = self.env['wa.task.session'].sudo()
        messages = self.env['wa.task.message'].sudo().search(
            [('direction', '=', 'out'), ('state', '=', 'queued')], order='id', limit=limit)
        for message in messages:
            session = Session.search([('user_id', '=', message.user_id.id)], limit=1) if message.user_id else Session
            use_template = bool(config['template_name']) and not (session and session._in_service_window())
            if use_template:
                payload = self._payload_for_template(message.phone, message.body, config)
            else:
                payload = self._payload_for_reply(message.phone, {'type': 'text', 'body': message.body})
            wamid, error = self._post_payload(payload, config)
            attempts = message.attempts + 1
            vals = {
                'attempts': attempts,
                'payload': json.dumps(payload, ensure_ascii=False),
                'message_type': 'template' if use_template else 'text',
            }
            if error:
                vals.update({'error': error, 'state': 'failed' if attempts >= MAX_ATTEMPTS else 'queued'})
            else:
                vals.update({'state': 'sent', 'error': False,
                             'wa_message_id': wamid if isinstance(wamid, str) else False})
            message.write(vals)
            if not modules.module.current_test:
                # never send the same message twice if a later one crashes the job
                self.env.cr.commit()
        return True
