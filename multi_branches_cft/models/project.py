from odoo import api, fields, models


class ProjectProject(models.Model):
    _name = 'project.project'
    _inherit = ['project.project', 'operating.branch.mixin']

    operating_branch_id = fields.Many2one(tracking=True)


class ProjectTask(models.Model):
    _name = 'project.task'
    _inherit = ['project.task', 'operating.branch.mixin']

    operating_branch_id = fields.Many2one(
        compute='_compute_operating_branch_id', store=True, readonly=False, precompute=True,
        default=None)

    @api.depends('project_id')
    def _compute_operating_branch_id(self):
        for task in self:
            if task.project_id.operating_branch_id:
                task.operating_branch_id = task.project_id.operating_branch_id
            elif not task.operating_branch_id:
                task.operating_branch_id = self.env.user._get_current_operating_branch()
