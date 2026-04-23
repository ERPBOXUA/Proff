from odoo import api, models

class OperatingBranch(models.Model):
    _inherit = 'operating.branch'

    @api.model
    def name_search(self, name='', args=None, operator='ilike', limit=100):
        # Логика фильтрации филиалов
        args = args or []
        user = self.env.user
        
        # Если пользователь НЕ администратор
        if not user.has_group('base.group_system'):
            # Если у пользователя есть разрешенные филиалы
            if user.operating_branch_ids:
                args.append(('id', 'in', user.operating_branch_ids.ids))
            else:
                # Если нет - показываем пустой список
                args.append(('id', '=', False))
        
        return super(OperatingBranch, self).name_search(name, args, operator, limit)