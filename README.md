# Landolfio

A Django-based asset and inventory management system with integrated Moneybird accounting synchronization.

![CI](https://github.com/JobDoesburg/landolfio/actions/workflows/ci.yaml/badge.svg?branch=master)
![Deploy](https://github.com/JobDoesburg/landolfio/actions/workflows/deploy.yaml/badge.svg?branch=master)

## Features

- **Asset & Inventory Management** - Comprehensive asset tracking with properties, categories, locations, status changes, and attachments
- **Automated Moneybird Sync** - Nightly synchronization to automatically link assets with Moneybird accounting
- **Scan Tag System** - Generate and manage QR codes/barcodes for physical asset identification
- **New Customer Registration** - Streamlined forms for onboarding regular and rental customers with SEPA mandate handling
- **Ticketing System** - Track and manage various types of tickets
- **Change Log** - Who changed or deleted what, with the old and new values, in the admin
- **Contact Management** - Maintain customer and contact records synced with Moneybird
- **MCP Server** - Search, view, add and edit assets and tickets, and process assets on Moneybird, from Claude and other MCP clients
- **Assistant** - Ask questions and give orders on every page, with approval for every change, and an hourly check for mistakes
- **Multi-language Support** - Dutch language support with internationalization framework

## Tech Stack

- **Framework**: Django 6.0
- **Python**: 3.12+
- **Database**: PostgreSQL 17
- **Task Queue**: Django Tasks with database backend
- **Web Server**: uWSGI behind Pangolin (HTTPS)
- **Storage**: S3-compatible object storage (Scaleway) via django-storages
- **Containerization**: Docker Compose
- **Deployment**: Self-hosted GitHub Actions runner — every push to `master` builds an image and auto-deploys to production

## Development Setup

### Prerequisites

- Python 3.12+
- [uv](https://docs.astral.sh/uv/getting-started/installation/)
- gettext (`brew install gettext` or `apt install gettext`), for the translations
- PostgreSQL (optional - SQLite used by default in development)

### Initial Setup

```bash
# Clone the repository
git clone <repository-url>
cd landolfio

# Install dependencies (creates .venv)
uv sync

# Install pre-commit hooks
uv run pre-commit install

# Navigate to Django project
cd landolfio

# Set development settings
export DJANGO_SETTINGS_MODULE=website.settings.development

# Initialize database
uv run python ./manage.py migrate

# Compile the translations, also after every change of a django.po
uv run python ./manage.py compilemessages

# (Optional) Load sample data
uv run python ./manage.py loaddata assets

# Start development server
uv run python ./manage.py runserver
```

The application will be available at `http://localhost:8000`

### Assistant

The assistant needs an API key from the [Claude Console](https://platform.claude.com/). Without a key, only the list of problems works.

```bash
export ANTHROPIC_API_KEY=...

# Optional, to use an AI gateway with a virtual API key instead of Anthropic directly.
export ANTHROPIC_BASE_URL=https://ai.example.com

# Optional, to look up invoices. Approved changes on Moneybird are real, also in development.
export MONEYBIRD_API_KEY=...
export MONEYBIRD_ADMINISTRATION_ID=...
```

- Users who are not a superuser need the permission `assistant.use_assistant`, and `assistant.view_bookkeeping` for purchases, bank transactions and reports. To change something on Moneybird, such as contacts, mandates, products, subscriptions, invoices, purchases and bank links, they need `assistant.change_moneybird`.
- The check for mistakes runs every hour when the task worker and the scheduler run. Otherwise, use "Check now" on `/assistant/problems/`.
- `ASSISTANT_AUTOMATIC_TICKETS=True` (an environment variable) creates tickets for new problems, except for differences with Moneybird in what is sold or amortized. It is off by default.
- The assistant proposes to remember what it learns, for everybody. `/assistant/memory/` shows it, to correct or delete.
- Conversations, including data of customers, are sent to Anthropic, and through the AI gateway when `ANTHROPIC_BASE_URL` is set.

### Common Commands

**Run development server:**
```bash
cd landolfio
export DJANGO_SETTINGS_MODULE=website.settings.development
uv run python ./manage.py runserver
```

**Create/apply database migrations:**
```bash
cd landolfio
uv run python ./manage.py makemigrations
uv run python ./manage.py migrate
```

**Run tests:**
```bash
cd landolfio
uv run python ./manage.py test --settings=website.settings.development
```

**Code quality checks:**
```bash
uv run black .
uv run pylint landolfio/
uv run pre-commit run --all-files
```

## Production Deployment

Production runs on `landolfio.vofdoesburg.nl` as a Docker Compose stack
managed by a self-hosted GitHub Actions runner installed on the VM. Every
push to `master` triggers `Build and push` (publishes the image to GHCR),
which in turn triggers `Deploy` (writes the compose stack + `.env` from
GitHub Environment secrets and rolls the containers).

See [`deploy/README.md`](deploy/README.md) for the full runbook: VM
prerequisites, runner installation, GitHub Environment secrets and
variables, image tagging strategy, and rollback procedure.

The stack consists of:

- **database** — PostgreSQL 17
- **web** — Django app served by uWSGI
- **task-worker** — background task processor
- **task-scheduler** — cron-based task scheduler

To cut a release, draft a GitHub Release with a `vX.Y.Z` tag — CI then
publishes a semver-tagged image alongside the immutable `sha-<sha>` tag.

## Architecture

### Background Tasks

Landolfio uses Django Tasks for asynchronous job processing with two separate services:

- **Task Scheduler** (`task-scheduler`) - Evaluates cron schedules and enqueues tasks
- **Task Worker** (`task-worker`) - Processes queued tasks from the database

#### Automated Tasks

**Nightly Contact and Subscription Sync** (3:05 and 3:15 AM daily)
- Makes the copy of every contact and running subscription the same as on Moneybird
- Reports a failure to Sentry, and tries again the next night

**Nightly Asset Sync** (3 AM daily)
- Fetches all assets from Moneybird, and takes over their values and disposals
- Automatically links unlinked assets based on name matching
- Logs sync statistics and unmatched assets

**Nightly Invoice Sync** (3:45 AM daily)
- Keeps the deposit and the unpaid amount of every sales invoice, to find deposits that were not returned
- The first time it fetches all invoices, which takes a while because of the limit of Moneybird. Other tasks wait for it

### Moneybird Integration

The system integrates with Moneybird accounting software for:
- Asset management and tracking
- Automated asset synchronization
- Financial data synchronization

Moneybird is always right about contacts, subscriptions and the value of assets.
Landolfio only keeps a copy, which is replaced every night. Webhooks just make
changes arrive sooner. Contacts are changed on Moneybird; from here, only a new
contact or the details that a customer changed are sent.

### MCP Server

Landolfio is an MCP server at `/mcp`. Users sign in with their own Landolfio
account over OAuth, and can disconnect an app under *Connected apps* in the
account menu. Only clients that publish their metadata on a host in
`OAUTH2_PROVIDER["CIMD_ALLOWED_HOSTS"]` can connect; by default that is Claude.

To connect Claude, add a custom connector with
`https://landolfio.vofdoesburg.nl/mcp`, without a trailing slash.

## Project Structure

```
landolfio/
├── accounting/          # Contact and subscription management
├── inventory/          # Core asset and inventory management
├── tickets/            # Ticketing system
├── new_customers/      # New customer registration forms
├── new_rental_customers/ # Rental customer registration forms
├── scantags/           # QR code/barcode generation for asset tagging
├── moneybird/          # Moneybird API integration layer
├── mcp_server/         # MCP server with OAuth login
├── ninox_import/       # Ninox database import utilities
├── website/            # Django project settings and configuration
├── inventory_frontend/ # Frontend UI components
└── locale/             # Internationalization/translation files
```

## Testing

Run the test suite:

```bash
cd landolfio
python ./manage.py test --settings=website.settings.development
```

Run with coverage:

```bash
uv run coverage run --source='.' manage.py test --settings=website.settings.development
uv run coverage report
```

## Contributing

1. Create a feature branch from `master`
2. Make your changes
3. Ensure all tests pass and code quality checks succeed
4. Submit a pull request to `master`

### Code Style

- Follow PEP 8 guidelines
- Use Black for code formatting (target Python 3.12)
- Run pylint before committing
- Pre-commit hooks will enforce style automatically

## About

Landolfio is custom business management software created by Job Doesburg for VOF Doesburg. While the code is open source and available for use, it is highly specialized for specific business needs and comes with no warranty or support.

## License

MIT License - You are free to use, fork, and modify this software for your own purposes. See the LICENSE file for details.

**Note**: This software is provided "as is" without warranty of any kind. No support or maintenance is guaranteed.
