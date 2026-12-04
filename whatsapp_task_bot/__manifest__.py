# -*- coding: utf-8 -*-
{
    'name': 'WhatsApp Task Bot',
    'version': '19.0.1.0.0',
    'summary': 'Manage projects, tasks, subtasks and checklists from WhatsApp '
               '(Meta WhatsApp Cloud API) with reminders and statuses',
    'description': """
WhatsApp bot for Odoo Project
=============================
* Meta WhatsApp Cloud API webhook (signature verified)
* Browse projects and tasks, open task cards, create tasks and subtasks
* Task checklists with statuses, responsible users and reminders
* Change task stage / status, deadline, comments from WhatsApp
* Notifications about assignment and stage changes
* Outgoing message queue and full message log
""",
    'category': 'Services/Project',
    'author': 'ERPBOX',
    'website': 'https://github.com/ERPBOXUA/Proff',
    'depends': ['project', 'mail'],
    'external_dependencies': {'python': ['requests']},
    'data': [
        'security/ir.model.access.csv',
        'data/ir_config_parameter.xml',
        'data/ir_cron.xml',
        'views/project_task_checklist_views.xml',
        'views/project_task_views.xml',
        'views/res_users_views.xml',
        'views/wa_task_message_views.xml',
        'views/res_config_settings_views.xml',
        'views/menus.xml',
    ],
    'installable': True,
    'application': False,
    'auto_install': False,
    'license': 'LGPL-3',
}
