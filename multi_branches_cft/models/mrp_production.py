from odoo import api, fields, models


class MrpProduction(models.Model):
    _name = 'mrp.production'
    _inherit = ['mrp.production', 'operating.branch.mixin']

    operating_branch_id = fields.Many2one(check_company=True, tracking=True)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get('operating_branch_id') and vals.get('picking_type_id'):
                branch = self.env['stock.picking.type'].browse(vals['picking_type_id']).operating_branch_id
                if branch:
                    vals['operating_branch_id'] = branch.id
        return super().create(vals_list)
