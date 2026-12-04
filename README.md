# Financial Tracker

A web-based personal finance application developed for **CSCE 3444 – Software Engineering** by **The Regal Eagles**.

## Team

- Grant Johosky
- Duncan Wrenn
- Johnny Zhou

## Overview

Financial Tracker is designed to help users keep track of their spending, budgets, income, and savings in one place. Users can manually enter transactions, manage budgets, establish savings goals, and view their financial activity through an interactive dashboard.

The application also supports family account management, allowing parents to manage the finances of linked child accounts while providing children with read-only access to their own financial information.

## Tech Stack

- **Frontend:** HTML, CSS, JavaScript, Jinja
- **Backend:** Python, Flask
- **Database:** SQLite
- **Design Pattern:** Strategy

Flask handles application logic, authentication, authorization, and communication between the user interface and database. SQLite stores account information, transactions, budgets, savings goals, family relationships, and other application data.

## Features

- User registration, login, and logout
- Session-based authentication and password hashing
- Password recovery
- Add, edit, and remove transactions
- Custom spending categories
- Budget creation and automatic progress tracking
- Income, expenses, balance, and savings tracking
- Savings goals, contributions, and completion milestones
- Interactive financial dashboard
- Dynamic spending visualizations
- Weekly, biweekly, monthly, quarterly, and yearly spending views
- Strategy design pattern for spending period calculations
- Parent and child account permissions
- Family account linking through secure invitation codes
- Parent dashboard account switching
- Read-only child dashboards
- Automatic SQLite database initialization and migrations

## How It Works

Users manually enter financial information such as transactions, income, budgets, and savings goals through an interactive dashboard.

The **Flask backend** processes this information and stores it in the **SQLite database**. JavaScript communicates with the backend through API requests to update the dashboard without requiring a page refresh. Financial data is used to calculate and display information such as:

- Total income, expenses, and current balance
- Savings rate
- Budget progress based on recorded expenses
- Savings goal progress and milestones
- Recommended monthly savings contributions
- Recent transactions
- Spending visualizations across weekly, biweekly, monthly, quarterly, and yearly periods

Users can also enable family management to link child accounts. Parents can switch between their own dashboard and the dashboards of their linked children, while children have read-only access to their own financial information.

Financial records remain separate for each account, and access is controlled through backend authorization checks.

## Project Status

**Active Development – Final Testing and Refinement**

All ten original functional requirements have been implemented, including authentication, transaction management, budgets, savings goals, financial visualizations, spending period selection, and parent and child account management.

The application supports automatic database migrations, centralized authorization, account isolation, and CSRF protection for state-changing requests.

Development is now focused on final regression testing, security verification, bug fixes, user interface improvements, and documentation. Live password recovery email delivery still requires verification.

## Password Recovery Configuration

The password recovery flow sends a one-time link that expires after 15 minutes by default. Copy the values from `.env.example` into your local environment and replace every placeholder before sending real email.

Required production settings:

- `SECRET_KEY`: a long random value used to sign recovery tokens and sessions
- `APP_BASE_URL`: the public application URL, including `https://`
- `MAIL_USERNAME` and `MAIL_PASSWORD`: SMTP credentials (use an app password when required)
- `MAIL_DEFAULT_SENDER`: the address shown in recovery email
- `SESSION_COOKIE_SECURE=true`: required when the deployed site uses HTTPS

For local PowerShell development, set a variable for the current terminal before starting Flask:

```powershell
$env:SECRET_KEY = "replace-with-a-long-random-value"
$env:MAIL_USERNAME = "your-email@example.com"
$env:MAIL_PASSWORD = "your-email-app-password"
$env:MAIL_DEFAULT_SENDER = "your-email@example.com"
$env:APP_BASE_URL = "http://127.0.0.1:5000"
python app.py
```

Do not commit real passwords or a production `SECRET_KEY`.

## Tests

Run the automated test suite, including token, password recovery, authentication, dashboard, transaction, spending strategy, family management, and authorization tests with:

```powershell
python -m unittest discover -s tests -v
```

Family management and permission tests can also be run independently:

```powershell
python -m unittest discover -s tests -p "test_family.py" -v
```

Full password recovery regression testing remains pending due to a Python environment compatibility issue involving Werkzeug and `hashlib.scrypt`.

## Spending Tracking Strategies

The spending summary uses the Strategy pattern in `strategies/tracking_periods.py`. The abstract `TrackingPeriodStrategy` interface defines reporting date ranges and chart buckets, with concrete weekly, biweekly, monthly, quarterly, and yearly strategies. A registry selects the strategy from the `period` query parameter, and `GET /api/spending/summary` uses that strategy to aggregate expense transactions. New reporting periods can be added by implementing the interface and registering the strategy without changing the reporting route.

## Family Accounts

Financial Tracker supports three user-facing account types:

| Account Type | Permissions |
|---|---|
| Standard | Full management access to their own financial information. |
| Parent | Full management access to their own finances and those of linked child accounts. |
| Child | Read-only access to their own financial information. |

### Creating a Family

1. Navigate to the Family Management page.
2. Select Enable Family Management to become a parent.
3. Generate an invitation code using the Invite Child button.
4. Share the invitation code with the intended child account.

Invitation codes are single-use, expire after 24 hours, and can be revoked before redemption.

### Joining a Family

New users can enter an invitation code during registration to create a linked child account. Existing standard users can enter an invitation code through the Family Management page.

Child accounts retain their own login credentials and financial records, but financial management permissions become read-only.

### Managing Child Accounts

Parents can switch between their own account and linked child accounts using the dashboard account selector. Parents can manage a linked child's transactions, budgets, savings goals, and contributions without combining financial records between accounts.

A parent can manage multiple children, while each child can have one linked parent.

### Unlinking Accounts

Either the parent or child can terminate the family relationship. Once unlinked, the parent immediately loses access to the child's financial information, and the child regains standard-user permissions.

Existing financial records and account credentials are preserved.

### Permission Enforcement

Family permissions are checked on every financial API request using current database roles and relationships. Unauthorized access and financial modifications are rejected by the backend, and state-changing requests require CSRF validation.