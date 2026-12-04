# Multi Branch (multi_branches_cft) — Odoo 19.0 CE

Manages the branches (operating units) of a company.

## Features
- **Branches** (`operating.branch`): address, logo, contacts, currency, parent branch, branch head,
  company, allowed users, warehouses. Menu: *Settings → Users & Companies → Branches*.
- **Users**: allowed branches + current branch (the current branch must be one of the allowed ones).
  The **switcher in the navbar** changes the current branch.
- **Branch field** (`operating_branch_id`) on: contacts, products (template and variant), sales orders,
  purchase orders, invoices/bills (and journal items), transfers, warehouses, manufacturing orders,
  employees, projects, tasks. Defaults to the user's current branch.
- **Automatic propagation**:
  SO → transfers, invoice; PO → receipts, bill; invoice → credit note;
  warehouse → transfers and MOs (when no source document); project → tasks.
- **Access restriction** (global record rules) on SO, PO, invoices/entries, journal items, transfers,
  warehouses, products and MOs: a user sees records **without a branch**, of their **allowed branches**,
  and **created by them**. The *Branches / Access All Branches* group (in the user form) lifts the
  restriction; portal users are not affected.
- In the branch selection lists a user only sees their allowed branches.
- Settings: *General Settings → Operating Branches* (shows the branch fields to everyone).

## Installation
1. Put the module in your addons path and update the apps list.
2. Install *Multi Branch*.
3. *Settings → General Settings → Operating Branches*: turn on *Multi Branch*.
4. Create branches and assign allowed branches/current branch in the user form.

## Upgrading from 18.0
Upgrade the module (`-u multi_branches_cft`): the migration
`migrations/19.0.1.0.0/post-migrate.py` moves the users' allowed branches from the old
`company_id` table into `operating_branch_res_users_rel`. Field and model names
(`operating.branch`, `operating_branch_id`) did not change.

## Tests
```bash
odoo-bin -d <db> -u multi_branches_cft --test-enable --test-tags /multi_branches_cft --stop-after-init
```
