from odoo import fields, models


class AccountMove(models.Model):
    _name = 'account.move'
    _inherit = ['account.move', 'operating.branch.mixin']

    operating_branch_id = fields.Many2one(check_company=True, tracking=True)

    def _reverse_moves(self, default_values_list=None, cancel=False):
        # Credit notes keep the branch of the original invoice.
        default_values_list = default_values_list or [{} for _move in self]
        for move, default_values in zip(self, default_values_list):
            default_values.setdefault('operating_branch_id', move.operating_branch_id.id)
        return super()._reverse_moves(default_values_list=default_values_list, cancel=cancel)


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'

    operating_branch_id = fields.Many2one(
        related='move_id.operating_branch_id', store=True, index='btree_not_null')
