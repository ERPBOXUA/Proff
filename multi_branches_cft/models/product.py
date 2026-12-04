from odoo import fields, models


class ProductTemplate(models.Model):
    _name = 'product.template'
    _inherit = ['product.template', 'operating.branch.mixin']


class ProductProduct(models.Model):
    _inherit = 'product.product'

    # A variant always belongs to the branch of its template.
    operating_branch_id = fields.Many2one(
        related='product_tmpl_id.operating_branch_id', store=True, readonly=False,
        index='btree_not_null')
