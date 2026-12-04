"""Migration from the 18.0 version of multi_branches_cft.

In 18.0 the "Allowed Branches" of users were stored in a relation table
literally named ``company_id`` (res_users_id, operating_branch_id).
Copy them into the new ``operating_branch_res_users_rel`` table.
"""
import logging

from odoo.tools.sql import column_exists, table_exists

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not table_exists(cr, 'company_id') or not column_exists(cr, 'company_id', 'operating_branch_id'):
        return
    cr.execute("""
        INSERT INTO operating_branch_res_users_rel (user_id, branch_id)
             SELECT old.res_users_id, old.operating_branch_id
               FROM company_id old
               JOIN res_users u ON u.id = old.res_users_id
               JOIN operating_branch b ON b.id = old.operating_branch_id
        ON CONFLICT DO NOTHING
    """)
    _logger.info("multi_branches_cft: migrated %s allowed branches of users", cr.rowcount)
    # The current branch must be one of the allowed ones.
    cr.execute("""
        INSERT INTO operating_branch_res_users_rel (user_id, branch_id)
             SELECT u.id, u.operating_branch_id
               FROM res_users u
              WHERE u.operating_branch_id IS NOT NULL
        ON CONFLICT DO NOTHING
    """)
    cr.execute("DROP TABLE company_id")
