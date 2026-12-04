from odoo import fields, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    multi_branch = fields.Boolean(string='Multi Branch')
    operating_branch_ids = fields.One2many('operating.branch', 'company_id', string='Operating Branches')
