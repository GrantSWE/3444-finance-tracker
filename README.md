# Financial Tracker

A web based personal finance application being developed for **CSCE 3444 – Software Engineering** by **The Regal Eagles**.

## Team

- Grant Johosky
- Duncan Wrenn
- Johnny Zhou

## Overview

Financial Tracker is designed to help users keep track of their spending, budgets, income, and savings in one place. Users will be able to enter transactions manually and view their financial activity through a simple dashboard.

## Tech Stack

- **Frontend:** HTML, CSS
- **Backend:** Python, Flask
- **Database:** SQLite

Flask will handle the application logic and communication between the user interface and database. SQLite will store account information, transactions, budgets, savings goals, and other application data.

## Planned Features

- User registration and login
- Password recovery
- Add, edit, and remove transactions
- Custom spending categories
- Budget creation and progress tracking
- Income and savings tracking
- Savings goals
- Financial dashboard
- Spending visualizations
- Weekly, bi-weekly, monthly, quarterly, and yearly views
- Parent and child account permissions

## How It Works

Users manually enter financial information such as transactions, income, budgets, and savings goals through an interactive dashboard.

The **Flask backend** processes this information and stores it in the **SQLite database**. JavaScript communicates with the backend to update the dashboard without requiring a page refresh. Financial data is used to calculate and display information such as:

- Total income, expenses, and current balance
- Savings rate
- Budget progress based on recorded expenses
- Savings goal progress and milestones
- Recent transactions
- Spending visualizations across weekly, biweekly, monthly, quarterly, and yearly periods

Parent accounts will have management access to linked child accounts, while child accounts will have read-only access to their own financial information. This functionality is planned for the next development phase.

## Project Status

**Active Development**

The core application is functional, including user registration, login, session authentication, transaction management, and an interactive financial dashboard. SQLite automatically initializes the database and applies schema migrations while preserving existing user data. Password recovery has been implemented, with live email delivery still requiring verification.

Budget management, savings goals, contributions, milestone tracking, and spending visualizations are now implemented. Users can select five spending periods through the dashboard, with reporting calculations handled by the Strategy design pattern.

The remaining major feature is parent and child account management, followed by final testing, security review, documentation, and visual improvements.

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

Run all token, password-recovery, authentication, dashboard, and transaction regression tests with:

```powershell
python -m unittest discover -s tests -v
```

## Spending Tracking Strategies

The spending summary uses the Strategy pattern in `strategies/tracking_periods.py`. The abstract `TrackingPeriodStrategy` interface defines reporting date ranges and chart buckets, with concrete weekly, biweekly, monthly, quarterly, and yearly strategies. A registry selects the strategy from the `period` query parameter, and `GET /api/spending/summary` uses that strategy to aggregate expense transactions. New reporting periods can be added by implementing the interface and registering the strategy without changing the reporting route.

## Family Accounts

Standard users can enable Family Management to become parents and generate 24-hour invitation codes. A new or existing standard account can redeem a code to become a linked child; the child keeps its own credentials and financial records but has read-only financial access. Parents can select linked children from the dashboard, manage authorized financial records, and unlink relationships. Children can leave a family and regain standard-user controls. Family permissions are checked on every financial API request using current database roles and relationships, and state-changing requests require CSRF validation.
