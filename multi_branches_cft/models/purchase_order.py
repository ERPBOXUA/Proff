from odoo import fields, models


class PurchaseOrder(models.Model):
    _name = 'purchase.order'
    _inherit = ['purchase.order', 'operating.branch.mixin']

    operating_branch_id = fields.Many2one(check_company=True, tracking=True)

    def _prepare_invoice(self):
        vals = super()._prepare_invoice()
        vals['operating_branch_id'] = self.operating_branch_id.id
        return vals

    def _prepare_picking(self):
        vals = super()._prepare_picking()
        vals['operating_branch_id'] = self.operating_branch_id.id
        return vals
