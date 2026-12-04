from odoo import api, fields, models
from odoo.exceptions import ValidationError


class OperatingBranch(models.Model):
    _name = 'operating.branch'
    _description = 'Operating Branch'
    _inherit = ['mail.thread']
    _order = 'sequence, name, id'
    _parent_store = True

    name = fields.Char(required=True, tracking=True, translate=False)
    code = fields.Char(help="Short code of the branch, e.g. used in reports.")
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    parent_id = fields.Many2one(
        'operating.branch', string='Parent Branch', index=True, ondelete='restrict',
        check_company=True)
    parent_path = fields.Char(index=True)
    child_ids = fields.One2many('operating.branch', 'parent_id', string='Child Branches')
    company_id = fields.Many2one(
        'res.company', string='Company', index=True, tracking=True,
        default=lambda self: self.env.company,
        help="Leave empty to share the branch between all companies.")
    partner_id = fields.Many2one(
        'res.partner', string='Partner', required=True, ondelete='restrict',
        help="Contact that holds the address of the branch.")
    logo = fields.Binary(related='partner_id.image_1920', string='Branch Logo', readonly=False)
    currency_id = fields.Many2one(
        'res.currency', string='Currency', required=True,
        default=lambda self: self.env.company.currency_id)
    account_no = fields.Char(string='Account No.')
    street = fields.Char(related='partner_id.street', readonly=False)
    street2 = fields.Char(related='partner_id.street2', readonly=False)
    zip = fields.Char(related='partner_id.zip', readonly=False)
    city = fields.Char(related='partner_id.city', readonly=False)
    state_id = fields.Many2one(related='partner_id.state_id', string='State', readonly=False)
    country_id = fields.Many2one(related='partner_id.country_id', string='Country', readonly=False)
    email = fields.Char(related='partner_id.email', readonly=False)
    phone = fields.Char(related='partner_id.phone', readonly=False)
    website = fields.Char(related='partner_id.website', readonly=False)
    vat = fields.Char(related='partner_id.vat', string='Tax ID', readonly=False)
    location = fields.Char()
    branch_head_user_id = fields.Many2one('res.users', string='Branch Head', tracking=True)
    user_ids = fields.Many2many(
        'res.users', 'operating_branch_res_users_rel', 'branch_id', 'user_id',
        string='Allowed Users')
    warehouse_ids = fields.One2many('stock.warehouse', 'operating_branch_id', string='Warehouses')

    _name_company_uniq = models.Constraint(
        'UNIQUE(name, company_id)',
        "The branch name must be unique per company!",
    )

    @api.constrains('parent_id')
    def _check_parent_id(self):
        if self._has_cycle():
            raise ValidationError(self.env._("You cannot create recursive branches."))

    @api.onchange('country_id')
    def _onchange_country_id(self):
        if self.country_id.currency_id:
            self.currency_id = self.country_id.currency_id

    @api.model_create_multi
    def create(self, vals_list):
        partner_fields = ('email', 'phone', 'website', 'vat', 'street', 'street2',
                          'zip', 'city', 'state_id', 'country_id')
        for vals in vals_list:
            if not vals.get('partner_id'):
                partner_vals = {
                    'name': vals.get('name'),
                    'is_company': True,
                    'company_id': vals.get('company_id', self.env.company.id),
                }
                if vals.get('logo'):
                    partner_vals['image_1920'] = vals['logo']
                partner_vals.update({f: vals[f] for f in partner_fields if f in vals})
                vals['partner_id'] = self.env['res.partner'].create(partner_vals).id
        branches = super().create(vals_list)
        branches.currency_id.filtered(lambda c: not c.active).sudo().active = True
        for branch in branches:
            if not branch.partner_id.operating_branch_id:
                branch.partner_id.operating_branch_id = branch
        return branches

    def write(self, vals):
        res = super().write(vals)
        if vals.get('currency_id'):
            self.currency_id.filtered(lambda c: not c.active).sudo().active = True
        return res

    @api.model
    def name_search(self, name='', domain=None, operator='ilike', limit=100):
        # Only suggest the branches the user is allowed to work with.
        if not self.env.context.get('all_operating_branches') and not self.env.user._has_all_branches_access():
            domain = list(domain or []) + [('id', 'in', self.env.user.operating_branch_ids.ids)]
        return super().name_search(name, domain, operator, limit)
