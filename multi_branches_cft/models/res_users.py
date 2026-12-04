from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError


class ResUsers(models.Model):
    _inherit = 'res.users'

    operating_branch_id = fields.Many2one(
        'operating.branch', string='Current Branch',
        help="Branch used by default on new documents.")
    operating_branch_ids = fields.Many2many(
        'operating.branch', 'operating_branch_res_users_rel', 'user_id', 'branch_id',
        string='Allowed Branches')
    branches_count = fields.Integer(compute='_compute_branches_count')
    has_all_branches_access = fields.Boolean(
        compute='_compute_has_all_branches_access',
        help="Technical field used by the branch record rules.")

    @property
    def SELF_READABLE_FIELDS(self):
        return super().SELF_READABLE_FIELDS + [
            'operating_branch_id', 'operating_branch_ids', 'has_all_branches_access']

    @api.depends_context('uid')
    def _compute_branches_count(self):
        count = self.env['operating.branch'].sudo().search_count([])
        self.branches_count = count

    @api.depends('all_group_ids')
    def _compute_has_all_branches_access(self):
        group = self.env.ref('multi_branches_cft.group_all_branches', raise_if_not_found=False)
        for user in self:
            user.has_all_branches_access = bool(group and group in user.all_group_ids)

    @api.constrains('operating_branch_id', 'operating_branch_ids')
    def _check_operating_branch(self):
        for user in self:
            if user.operating_branch_id and user.operating_branch_id not in user.operating_branch_ids:
                raise ValidationError(self.env._(
                    "The current branch of %(user)s must be one of the allowed branches.",
                    user=user.name))

    @api.onchange('operating_branch_ids')
    def _onchange_operating_branch_ids(self):
        if self.operating_branch_id not in self.operating_branch_ids._origin:
            self.operating_branch_id = self.operating_branch_ids[:1]._origin

    def _has_all_branches_access(self):
        self.ensure_one()
        return self.has_all_branches_access

    def _get_current_operating_branch(self):
        """Return the branch to use by default on new records (may be empty)."""
        self.ensure_one()
        branch = self.sudo().operating_branch_id
        company_ids = self.env.companies.ids
        if branch and branch.company_id and branch.company_id.id not in company_ids:
            return self.env['operating.branch']
        return self.env['operating.branch'].browse(branch.id)

    @api.model
    def get_operating_branch_switcher_data(self):
        """Data for the navbar branch switcher."""
        user = self.env.user.sudo()
        company_ids = self.env.companies.ids
        branches = user.operating_branch_ids.filtered(
            lambda b: not b.company_id or b.company_id.id in company_ids)
        return {
            'current': user.operating_branch_id.id or False,
            'branches': [{'id': b.id, 'name': b.display_name} for b in branches],
        }

    @api.model
    def switch_operating_branch(self, branch_id):
        """Change the current branch of the logged-in user."""
        user = self.env.user.sudo()
        branch = self.env['operating.branch'].sudo().browse(branch_id).exists() if branch_id else False
        if branch and branch not in user.operating_branch_ids:
            raise AccessError(self.env._("You are not allowed to work in branch %s.", branch.display_name))
        user.operating_branch_id = branch
        return True
