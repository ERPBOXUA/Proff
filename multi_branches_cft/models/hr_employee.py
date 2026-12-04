from odoo import fields, models


class HrEmployee(models.Model):
    _name = 'hr.employee'
    _inherit = ['hr.employee', 'operating.branch.mixin']

    operating_branch_id = fields.Many2one(check_company=True, tracking=True)
