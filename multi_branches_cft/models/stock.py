from odoo import api, fields, models


class StockWarehouse(models.Model):
    _name = 'stock.warehouse'
    _inherit = ['stock.warehouse', 'operating.branch.mixin']

    operating_branch_id = fields.Many2one(check_company=True)


class StockPickingType(models.Model):
    _inherit = 'stock.picking.type'

    operating_branch_id = fields.Many2one(
        related='warehouse_id.operating_branch_id', store=True, index='btree_not_null')


class StockPicking(models.Model):
    _name = 'stock.picking'
    _inherit = ['stock.picking', 'operating.branch.mixin']

    operating_branch_id = fields.Many2one(check_company=True, tracking=True)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if 'operating_branch_id' not in vals or not vals['operating_branch_id']:
                branch = self._get_operating_branch_from_vals(vals)
                if branch:
                    vals['operating_branch_id'] = branch.id
        return super().create(vals_list)

    @api.model
    def _get_operating_branch_from_vals(self, vals):
        """Branch of the source document, else the branch of the warehouse."""
        if vals.get('sale_id'):
            branch = self.env['sale.order'].browse(vals['sale_id']).operating_branch_id
            if branch:
                return branch
        if vals.get('picking_type_id'):
            branch = self.env['stock.picking.type'].browse(vals['picking_type_id']).operating_branch_id
            if branch:
                return branch
        return self.env['operating.branch']


class StockMove(models.Model):
    _inherit = 'stock.move'

    def _get_new_picking_values(self):
        vals = super()._get_new_picking_values()
        sale = self.sale_line_id.order_id[:1]
        purchase = self.purchase_line_id.order_id[:1]
        branch = sale.operating_branch_id or purchase.operating_branch_id
        if branch:
            vals['operating_branch_id'] = branch.id
        return vals
