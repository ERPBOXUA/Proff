from odoo import fields, models, api


class TeamDetail(models.Model):
    _name = 'team.detail'
    _description = 'Team Detail'

    name = fields.Char(string="Team Name")
    partner_ids = fields.Many2many(comodel_name='res.partner', string='Members')
