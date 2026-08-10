from odoo import models, fields, api


class CalendarEvent(models.Model):
    _inherit = 'calendar.event'

    team_ids = fields.Many2many(comodel_name='team.detail', string='Team')

    presenter_id = fields.Many2one(comodel_name='res.partner', string='Presenter')
    facilitator_id = fields.Many2one(comodel_name='res.partner', string='Facilitator')
    note_taker_id = fields.Many2one(comodel_name='res.partner', string='Note Taker')
    timekeeper_id = fields.Many2one(comodel_name='res.partner', string='Time Keeper')

    next_meeting = fields.Datetime(string="Next Meeting")
    agenda_topics = fields.Html(string="Agenda Topics")
    action_items = fields.Html(string="Action Items")
    conclusion = fields.Html(string="Conclusion")

    @api.onchange('team_ids')
    def _onchange_team_ids(self):
        member_ids = []
        for team_id in self.team_ids:
            member_ids += team_id.partner_ids.ids
        member_ids = list(set(member_ids))
        self.partner_ids = [(6, 0, member_ids)]
