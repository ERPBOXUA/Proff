from odoo import Command
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestMultiBranch(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Branch = cls.env['operating.branch']
        cls.branch_a = cls.Branch.create({'name': 'Branch A', 'city': 'Kyiv'})
        cls.branch_b = cls.Branch.create({'name': 'Branch B', 'city': 'Lviv'})
        cls.user_a = cls.env['res.users'].create({
            'name': 'Branch A user',
            'login': 'branch_a_user',
            'group_ids': [Command.set([
                cls.env.ref('base.group_user').id,
                cls.env.ref('sales_team.group_sale_salesman_all_leads').id,
                cls.env.ref('purchase.group_purchase_user').id,
                cls.env.ref('stock.group_stock_user').id,
                cls.env.ref('account.group_account_invoice').id,
                cls.env.ref('multi_branches_cft.group_multi_branch').id,
            ])],
            'operating_branch_ids': [Command.set(cls.branch_a.ids)],
            'operating_branch_id': cls.branch_a.id,
        })
        cls.partner = cls.env['res.partner'].create({'name': 'Customer'})
        cls.product = cls.env['product.product'].create({
            'name': 'Storable', 'is_storable': True, 'list_price': 10.0, 'standard_price': 5.0,
        })
        cls.warehouse = cls.env['stock.warehouse'].search([('company_id', '=', cls.env.company.id)], limit=1)
        cls.env['stock.quant']._update_available_quantity(cls.product, cls.warehouse.lot_stock_id, 100)

    def test_branch_creates_partner(self):
        self.assertTrue(self.branch_a.partner_id)
        self.assertEqual(self.branch_a.partner_id.city, 'Kyiv')
        self.assertEqual(self.branch_a.partner_id.operating_branch_id, self.branch_a)

    def test_recursion(self):
        self.branch_b.parent_id = self.branch_a
        with self.assertRaises(UserError):
            self.branch_a.parent_id = self.branch_b

    def test_current_branch_must_be_allowed(self):
        with self.assertRaises(ValidationError):
            self.user_a.operating_branch_id = self.branch_b

    def test_default_branch_from_user(self):
        order = self.env['sale.order'].with_user(self.user_a).create({'partner_id': self.partner.id})
        self.assertEqual(order.operating_branch_id, self.branch_a)

    def test_switch_branch(self):
        users = self.env['res.users'].with_user(self.user_a)
        with self.assertRaises(AccessError):
            users.switch_operating_branch(self.branch_b.id)
        self.user_a.operating_branch_ids = [Command.link(self.branch_b.id)]
        users.switch_operating_branch(self.branch_b.id)
        self.assertEqual(self.user_a.operating_branch_id, self.branch_b)
        data = users.get_operating_branch_switcher_data()
        self.assertEqual(data['current'], self.branch_b.id)
        self.assertEqual({b['id'] for b in data['branches']}, {self.branch_a.id, self.branch_b.id})

    def test_name_search_limited_to_allowed(self):
        names = [r[0] for r in self.Branch.with_user(self.user_a).name_search('Branch')]
        self.assertEqual(names, self.branch_a.ids)

    def test_record_rules(self):
        order_b = self.env['sale.order'].create({
            'partner_id': self.partner.id, 'operating_branch_id': self.branch_b.id})
        order_none = self.env['sale.order'].create({
            'partner_id': self.partner.id, 'operating_branch_id': False})
        visible = self.env['sale.order'].with_user(self.user_a).search(
            [('id', 'in', (order_b | order_none).ids)])
        self.assertEqual(visible, order_none)
        with self.assertRaises(AccessError):
            order_b.with_user(self.user_a).read(['name'])
        # sale picking/invoice of branch B are hidden too
        with self.assertRaises(AccessError):
            order_b.with_user(self.user_a).write({'note': 'x'})
        # "Access all branches" lifts the restriction
        self.user_a.group_ids = [Command.link(self.env.ref('multi_branches_cft.group_all_branches').id)]
        visible = self.env['sale.order'].with_user(self.user_a).search(
            [('id', 'in', (order_b | order_none).ids)])
        self.assertEqual(visible, order_b | order_none)

    def test_sale_flow_propagates_branch(self):
        order = self.env['sale.order'].create({
            'partner_id': self.partner.id,
            'operating_branch_id': self.branch_b.id,
            'order_line': [Command.create({'product_id': self.product.id, 'product_uom_qty': 2})],
        })
        order.action_confirm()
        self.assertTrue(order.picking_ids)
        self.assertEqual(order.picking_ids.operating_branch_id, self.branch_b)
        order.picking_ids.move_ids.quantity = 2
        order.picking_ids.button_validate()
        invoice = order._create_invoices()
        self.assertEqual(invoice.operating_branch_id, self.branch_b)
        self.assertEqual(invoice.line_ids.operating_branch_id, self.branch_b)
        invoice.action_post()
        refund = invoice._reverse_moves()
        self.assertEqual(refund.operating_branch_id, self.branch_b)

    def test_purchase_flow_propagates_branch(self):
        po = self.env['purchase.order'].create({
            'partner_id': self.partner.id,
            'operating_branch_id': self.branch_a.id,
            'order_line': [Command.create({'product_id': self.product.id, 'product_qty': 3})],
        })
        po.button_confirm()
        self.assertTrue(po.picking_ids)
        self.assertEqual(po.picking_ids.operating_branch_id, self.branch_a)
        po.picking_ids.move_ids.quantity = 3
        po.picking_ids.button_validate()
        po.action_create_invoice()
        self.assertEqual(po.invoice_ids.operating_branch_id, self.branch_a)

    def test_warehouse_branch_on_picking_and_mo(self):
        self.warehouse.operating_branch_id = self.branch_b
        picking = self.env['stock.picking'].create({
            'picking_type_id': self.warehouse.out_type_id.id,
            'operating_branch_id': False,
        })
        self.assertEqual(picking.operating_branch_id, self.branch_b)
        component = self.env['product.product'].create({'name': 'Component', 'is_storable': True})
        self.env['mrp.bom'].create({
            'product_tmpl_id': self.product.product_tmpl_id.id,
            'bom_line_ids': [Command.create({'product_id': component.id, 'product_qty': 1})],
        })
        mo = self.env['mrp.production'].create({
            'product_id': self.product.id,
            'picking_type_id': self.warehouse.manu_type_id.id,
            'operating_branch_id': False,
        })
        self.assertEqual(mo.operating_branch_id, self.branch_b)

    def test_product_variant_follows_template(self):
        self.product.product_tmpl_id.operating_branch_id = self.branch_a
        self.assertEqual(self.product.operating_branch_id, self.branch_a)

    def test_task_follows_project(self):
        project = self.env['project.project'].create({
            'name': 'Branch project', 'operating_branch_id': self.branch_b.id})
        task = self.env['project.task'].create({'name': 'T', 'project_id': project.id})
        self.assertEqual(task.operating_branch_id, self.branch_b)

    def test_invoice_form_default(self):
        move_form = Form(self.env['account.move'].with_user(self.user_a).with_context(
            default_move_type='out_invoice'))
        move_form.partner_id = self.partner
        self.assertEqual(move_form.operating_branch_id, self.branch_a)
