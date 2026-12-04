from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    multi_branch = fields.Boolean(related='company_id.multi_branch', readonly=False, string='Branches Used')
    group_multi_branch = fields.Boolean(
        'Multi Branch', implied_group='multi_branches_cft.group_multi_branch',
        help="Manage several branches (operating units) of your company.")
