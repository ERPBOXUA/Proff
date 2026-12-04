from odoo import api, fields, models


class OperatingBranchMixin(models.AbstractModel):
    """Adds a ``operating_branch_id`` field whose default is the current branch of the user."""
    _name = 'operating.branch.mixin'
    _description = 'Operating Branch Mixin'

    operating_branch_id = fields.Many2one(
        'operating.branch', string='Branch', index='btree_not_null',
        default=lambda self: self._default_operating_branch_id(),
    )

    @api.model
    def _default_operating_branch_id(self):
        return self.env.user._get_current_operating_branch()
