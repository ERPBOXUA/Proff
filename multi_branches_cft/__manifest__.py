{
    'name': 'Multi Branch',
    'version': '19.0.1.0.0',
    'category': 'Productivity',
    'summary': 'Manage multiple branches (operating units) inside a company',
    'description': """
Multi Branch for Odoo 19.0 Community
====================================
* Operating branches (address, logo, parent branch, branch head, company)
* Allowed branches and current branch per user, with a branch switcher in the navbar
* Branch on contacts, products, sales, purchases, invoices and bills, transfers,
  warehouses, manufacturing orders, employees, projects and tasks
* The branch carries over automatically: sale/purchase order -> invoice/bill and transfers,
  warehouse -> transfers and manufacturing orders, project -> tasks
* Record rules: users only see records of their allowed branches
  (plus records with no branch and records they created themselves)
* "Access all branches" group to bypass the branch restriction
""",
    'author': 'ERPBOX',
    'license': 'LGPL-3',
    'depends': [
        'web', 'mail', 'base_setup',
        'hr', 'account', 'stock', 'mrp', 'sale_management', 'purchase',
        'sale_stock', 'purchase_stock', 'project',
    ],
    'data': [
        'security/security.xml',
        'security/ir.model.access.csv',
        'views/operating_branch_views.xml',
        'views/res_users_views.xml',
        'views/res_config_settings_views.xml',
        'views/res_partner_views.xml',
        'views/product_views.xml',
        'views/sale_order_views.xml',
        'views/purchase_order_views.xml',
        'views/account_move_views.xml',
        'views/stock_views.xml',
        'views/mrp_production_views.xml',
        'views/hr_employee_views.xml',
        'views/project_views.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'multi_branches_cft/static/src/systray/*',
        ],
    },
    'images': ['static/description/main_screen.png'],
    'installable': True,
    'application': True,
}
