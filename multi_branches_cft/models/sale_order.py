from odoo import fields, models


class SaleOrder(models.Model):
    _name = 'sale.order'
    _inherit = ['sale.order', 'operating.branch.mixin']

    operating_branch_id = fields.Many2one(check_company=True, tracking=True)

    def _prepare_invoice(self):
        vals = super()._prepare_invoice()
        vals['operating_branch_id'] = self.operating_branch_id.id
        return vals
