document.addEventListener("DOMContentLoaded", () => {
  const dashboard = document.querySelector("#dashboard");

  if (!dashboard) {
    return;
  }

  const transactionsUrl = dashboard.dataset.transactionsUrl;
  const budgetsUrl = dashboard.dataset.budgetsUrl;
  const budgetSummaryUrl = dashboard.dataset.budgetSummaryUrl;
  const spendingSummaryUrl = dashboard.dataset.spendingSummaryUrl;
  const goalsUrl = "/api/savings-goals";
  const loginUrl = dashboard.dataset.loginUrl;
  const currentRole = dashboard.dataset.currentRole;
  const csrfToken = dashboard.dataset.csrfToken;
  const nativeFetch = window.fetch.bind(window);
  window.fetch = (input, init = {}) => {
    const requestInit = { ...init, headers: new Headers(init.headers || {}) };
    requestInit.headers.set("X-CSRF-Token", csrfToken);
    const selector = document.querySelector("#managed-account");
    const ownId = String(document.body.dataset.userId || "");
    const targetId = selector && selector.value && selector.value !== ownId ? selector.value : null;
    const url = new URL(input instanceof Request ? input.url : input, window.location.origin);
    if (targetId && url.pathname.startsWith("/api/") && !url.pathname.startsWith("/api/family")) {
      if ((requestInit.method || "GET").toUpperCase() === "GET") {
        url.searchParams.set("user_id", targetId);
        input = url.toString();
      } else if ((requestInit.method || "GET").toUpperCase() === "DELETE" || !requestInit.body) {
        url.searchParams.set("user_id", targetId);
        input = url.toString();
      } else if (requestInit.body && typeof requestInit.body === "string") {
        try { const payload = JSON.parse(requestInit.body); payload.user_id = Number(targetId); requestInit.body = JSON.stringify(payload); } catch (error) { /* non-JSON request */ }
      }
    }
    return nativeFetch(input, requestInit);
  };
  const status = document.querySelector("#dashboard-status");
  const transactionsBody = document.querySelector("#transactions-body");
  const emptyState = document.querySelector("#transactions-empty");
  const transactionCount = document.querySelector("#transaction-count");
  const dialog = document.querySelector("#transaction-dialog");
  const form = document.querySelector("#transaction-form");
  const formTitle = document.querySelector("#transaction-dialog-title");
  const formMessage = document.querySelector("#transaction-form-message");
  const saveButton = document.querySelector("#save-transaction");
  let transactions = [];
  let editingTransactionId = null;
  let budgets = [];
  let editingBudgetId = null;
  const budgetDialog = document.querySelector("#budget-dialog");
  const budgetForm = document.querySelector("#budget-form");
  const budgetList = document.querySelector("#budget-list");
  const budgetMessage = document.querySelector("#budget-message");
  const goalsList = document.querySelector("#goals-list");
  const goalMessage = document.querySelector("#goal-message");
  const goalDialog = document.querySelector("#goal-dialog");
  const goalForm = document.querySelector("#goal-form");
  const contributionDialog = document.querySelector("#contribution-dialog");
  const contributionForm = document.querySelector("#contribution-form");
  let goals = [];
  let editingGoalId = null;
  let contributionGoalId = null;
  let selectedSpendingPeriod = "monthly";
  let spendingRequestId = 0;
  const spendingPeriod = document.querySelector("#spending-period");
  const spendingChart = document.querySelector("#spending-chart");
  const spendingLabels = document.querySelector("#spending-labels");
  const spendingRange = document.querySelector("#spending-range");

  const currencyFormatter = new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
  });

  const compactCurrencyFormatter = new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: 0,
  });

  const formatCurrency = (value) => currencyFormatter.format(Number(value) || 0);

  const formatDate = (value) => {
    const parsedDate = new Date(`${value}T00:00:00`);
    return new Intl.DateTimeFormat("en-US", {
      month: "short",
      day: "numeric",
      year: "numeric",
    }).format(parsedDate);
  };

  const setStatus = (message = "", isError = false) => {
    status.textContent = message;
    status.classList.toggle("is-error", isError);
  };

  const handleApiResponse = async (response) => {
    if (response.status === 401) {
      window.location.assign(loginUrl);
      throw new Error("Your session has expired. Please log in again.");
    }

    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(data.error || "The request could not be completed.");
    }
    return data;
  };

  const calculateTotals = () => {
    const totals = transactions.reduce(
      (summary, transaction) => {
        const amount = Number(transaction.amount) || 0;
        if (transaction.type === "income") {
          summary.income += amount;
        } else if (transaction.type === "expense") {
          summary.expenses += amount;
        }
        return summary;
      },
      { income: 0, expenses: 0 }
    );

    const balance = totals.income - totals.expenses;
    const savingsRate = totals.income > 0 ? (balance / totals.income) * 100 : 0;

    document.querySelector("#current-balance").textContent = formatCurrency(balance);
    document.querySelector("#total-income").textContent = formatCurrency(totals.income);
    document.querySelector("#total-expenses").textContent = formatCurrency(totals.expenses);
    document.querySelector("#savings-rate").textContent = `${savingsRate.toFixed(1)}%`;
  };

  const renderSpendingChart = (summary) => {
    spendingChart.replaceChildren();
    spendingLabels.replaceChildren();
    spendingChart.style.gridTemplateColumns = `repeat(${summary.spending.length}, minmax(0, 1fr))`;
    spendingLabels.style.gridTemplateColumns = `repeat(${summary.labels.length}, minmax(0, 1fr))`;
    const highestExpense = Math.max(...summary.spending, 0);
    summary.spending.forEach((amount, index) => {
      const bar = document.createElement("span");
      bar.style.height = highestExpense > 0 ? `${Math.max((amount / highestExpense) * 100, 8)}%` : "4%";
      bar.setAttribute("aria-label", `${summary.labels[index]}: ${formatCurrency(amount)}`);
      const value = document.createElement("b"); value.textContent = compactCurrencyFormatter.format(amount); bar.append(value); spendingChart.append(bar);
      const label = document.createElement("span"); label.textContent = summary.labels[index]; spendingLabels.append(label);
    });
    spendingRange.textContent = `${formatDate(summary.start_date)} – ${formatDate(summary.end_date)}`;
    document.querySelector("#spending-total").textContent = formatCurrency(summary.total_spending);
  };

  const loadSpendingSummary = async () => {
    const requestId = ++spendingRequestId;
    spendingRange.textContent = "Loading spending...";
    try {
      const response = await fetch(`${spendingSummaryUrl}?period=${encodeURIComponent(selectedSpendingPeriod)}`, { headers: { Accept: "application/json" } });
      const summary = await handleApiResponse(response);
      if (requestId !== spendingRequestId) return;
      renderSpendingChart(summary);
    } catch (error) {
      if (requestId !== spendingRequestId) return;
      spendingRange.textContent = error.message;
      spendingChart.replaceChildren(); spendingLabels.replaceChildren(); document.querySelector("#spending-total").textContent = formatCurrency(0);
    }
  };

  const createCell = (content, className = "") => {
    const cell = document.createElement("td");
    cell.className = className;
    if (content instanceof Node) {
      cell.append(content);
    } else {
      cell.textContent = content;
    }
    return cell;
  };

  const renderTransactions = () => {
    transactionsBody.replaceChildren();
    emptyState.hidden = transactions.length !== 0;
    transactionCount.textContent = `${transactions.length} ${
      transactions.length === 1 ? "transaction" : "transactions"
    }`;

    transactions.forEach((transaction) => {
      const row = document.createElement("tr");

      const title = document.createElement("div");
      title.className = "transaction-title";
      title.textContent = transaction.title;
      if (transaction.description) {
        const description = document.createElement("small");
        description.textContent = transaction.description;
        title.append(description);
      }

      const type = document.createElement("span");
      type.className = `transaction-type transaction-type--${transaction.type}`;
      type.textContent = transaction.type;

      const actions = document.createElement("div");
      actions.className = "row-actions";

      const editButton = document.createElement("button");
      editButton.className = "row-action";
      editButton.type = "button";
      editButton.dataset.action = "edit";
      editButton.dataset.transactionId = transaction.id;
      editButton.textContent = "Edit";

      const deleteButton = document.createElement("button");
      deleteButton.className = "row-action row-action--delete";
      deleteButton.type = "button";
      deleteButton.dataset.action = "delete";
      deleteButton.dataset.transactionId = transaction.id;
      deleteButton.textContent = "Delete";

      if (currentRole !== "child") actions.append(editButton, deleteButton);
      const signedAmount = `${transaction.type === "income" ? "+" : "−"}${formatCurrency(
        transaction.amount
      )}`;

      row.append(
        createCell(formatDate(transaction.date)),
        createCell(title),
        createCell(transaction.category),
        createCell(type),
        createCell(signedAmount, transaction.type === "income" ? "positive" : "negative"),
        createCell(actions)
      );
      transactionsBody.append(row);
    });
  };

  const renderDashboard = () => {
    calculateTotals();
    renderTransactions();
  };

  const renderBudgets = (summary) => {
    budgetList.replaceChildren();
    if (!summary.budgets.length) {
      const message = document.createElement("p");
      message.className = "budget-message";
      message.textContent = "No budgets yet. Add a budget to start tracking spending.";
      budgetList.append(message);
      return;
    }
    summary.budgets.forEach((budget) => {
      const row = document.createElement("article");
      row.className = `budget-row${budget.is_over_budget ? " budget-row--over" : ""}`;
      const percent = Math.max(0, Number(budget.utilization_percentage) || 0);
      const progress = Math.min(percent, 100);
      row.innerHTML = `<div class="budget-label"><div><strong></strong><span></span></div><span class="budget-actions"></span></div><div class="progress-track"><span style="width:${progress}%"></span></div><div class="budget-meta"><span></span><span></span></div>`;
      row.querySelector("strong").textContent = budget.budget_name;
      row.querySelector(".budget-label span").textContent = `${budget.category} · ${budget.period}`;
      row.querySelector(".budget-meta span:first-child").textContent = `${formatCurrency(budget.spent_amount)} of ${formatCurrency(budget.limit_amount)} used`;
      row.querySelector(".budget-meta span:last-child").textContent = budget.is_over_budget ? `Over by ${formatCurrency(Math.abs(budget.remaining_amount))}` : `${formatCurrency(budget.remaining_amount)} remaining`;
      const actions = row.querySelector(".budget-actions");
      if (currentRole !== "child") [ ["Edit", "edit-budget"], ["Delete", "delete-budget"] ].forEach(([label, action]) => {
        const button = document.createElement("button"); button.type = "button"; button.className = `row-action${action === "delete-budget" ? " row-action--delete" : ""}`; button.dataset.action = action; button.dataset.budgetId = budget.id; button.textContent = label; actions.append(button);
      });
      budgetList.append(row);
    });
  };

  const loadBudgets = async () => {
    budgetMessage.textContent = "Loading budgets...";
    try {
      const response = await fetch(budgetSummaryUrl, { headers: { Accept: "application/json" } });
      const data = await handleApiResponse(response); budgets = data.budgets; renderBudgets(data);
    } catch (error) { budgetMessage.textContent = error.message; }
  };

  const renderGoals = () => {
    goalsList.replaceChildren();
    if (!goals.length) { const empty = document.createElement("p"); empty.className = "goal-message"; empty.textContent = "No savings goals yet. Add a goal to start tracking progress."; goalsList.append(empty); return; }
    goals.forEach((goal) => {
      const card = document.createElement("article"); card.className = `goal-card goal-card--${goal.status}`;
      const progress = Math.min(Math.max(Number(goal.progress_percentage) || 0, 0), 100);
      card.innerHTML = `<div class="goal-card-header"><div><strong></strong><span></span></div><span class="goal-status"></span></div><div class="goal-amounts"><span></span><span></span></div><div class="goal-progress"><div class="progress-track"><span style="width:${progress}%"></span></div><div class="milestones"><span>25%</span><span>50%</span><span>75%</span><span>100%</span></div></div><div class="goal-details"><span></span><span></span></div><div class="goal-actions"></div>`;
      card.querySelector("strong").textContent = goal.goal_name;
      card.querySelector(".goal-card-header div span").textContent = `Due ${formatDate(goal.target_date)}`;
      card.querySelector(".goal-status").textContent = goal.status === "completed" ? "Completed" : goal.status === "overdue" ? "Overdue" : `${goal.progress_percentage.toFixed(1)}% complete`;
      card.querySelector(".goal-amounts span:first-child").textContent = `${formatCurrency(goal.current_amount)} saved`;
      card.querySelector(".goal-amounts span:last-child").textContent = `of ${formatCurrency(goal.target_amount)}`;
      card.querySelector(".goal-details span:first-child").textContent = goal.status === "completed" ? "Goal reached" : goal.status === "overdue" ? "Past target date" : `${formatCurrency(goal.remaining_amount)} remaining`;
      card.querySelector(".goal-details span:last-child").textContent = goal.status === "completed" ? "No future savings needed" : goal.status === "overdue" ? "Target date passed" : `${formatCurrency(goal.required_monthly_savings)}/month recommended`;
      card.querySelectorAll(".milestones span").forEach((milestone, index) => {
        const percentage = (index + 1) * 25;
        milestone.style.left = `${percentage}%`;
        milestone.classList.toggle("is-achieved", goal.reached_milestone.includes(percentage));
      });
      const actions = card.querySelector(".goal-actions");
      if (currentRole !== "child") [["Add Contribution", "contribute-goal"], ["Edit", "edit-goal"], ["Delete", "delete-goal"]].forEach(([label, action]) => { const b = document.createElement("button"); b.type = "button"; b.className = `row-action${action === "delete-goal" ? " row-action--delete" : ""}`; b.dataset.action = action; b.dataset.goalId = goal.id; b.textContent = label; actions.append(b); });
      goalsList.append(card);
    });
  };

  const loadGoals = async () => {
    goalMessage.textContent = "Loading savings goals...";
    try { const data = await handleApiResponse(await fetch(`${goalsUrl}/milestones`, { headers: { Accept: "application/json" } })); goals = data.milestones; renderGoals(); }
    catch (error) { goalMessage.textContent = error.message; }
  };

  const loadManagedAccounts = async () => {
    if (currentRole !== "parent") return;
    try {
      const family = await handleApiResponse(await nativeFetch("/api/family", { headers: { Accept: "application/json", "X-CSRF-Token": csrfToken } }));
      const selector = document.querySelector("#managed-account");
      family.children.forEach((child) => { const option = document.createElement("option"); option.value = child.id; option.textContent = `${child.full_name} (${child.username})`; selector.append(option); });
      const requestedAccount = new URLSearchParams(window.location.search).get("user_id");
      if (requestedAccount && [...selector.options].some((option) => option.value === requestedAccount)) selector.value = requestedAccount;
      const updateIndicator = () => { const indicator = document.querySelector("#managed-account-indicator"); if (selector.value === String(sessionUserId)) { indicator.hidden = true; } else { indicator.hidden = false; indicator.textContent = `You are managing ${selector.options[selector.selectedIndex].textContent}'s financial account.`; } };
      updateIndicator();
      selector.addEventListener("change", () => { [dialog, budgetDialog, goalDialog, contributionDialog].forEach((item) => { if (item.open) item.close(); }); updateIndicator(); loadTransactions(); });
      await loadTransactions();
    } catch (error) { setStatus(error.message, true); }
  };

  const loadTransactions = async () => {
    setStatus("Loading your financial activity...");
    try {
      const response = await fetch(transactionsUrl, {
        headers: { Accept: "application/json" },
      });
      const data = await handleApiResponse(response);
      transactions = data.transactions;
      renderDashboard();
      await loadSpendingSummary();
      await loadBudgets();
      await loadGoals();
      setStatus("");
    } catch (error) {
      setStatus(error.message, true);
    }
  };

  const setDefaultDate = () => {
    const today = new Date();
    const localDate = new Date(today.getTime() - today.getTimezoneOffset() * 60000);
    form.elements.date.value = localDate.toISOString().split("T")[0];
  };

  const openTransactionForm = (transaction = null) => {
    form.reset();
    formMessage.hidden = true;
    editingTransactionId = transaction ? transaction.id : null;
    formTitle.textContent = transaction ? "Edit Transaction" : "Add Transaction";
    saveButton.textContent = transaction ? "Update Transaction" : "Save Transaction";

    if (transaction) {
      form.elements.title.value = transaction.title;
      form.elements.amount.value = Number(transaction.amount).toFixed(2);
      form.elements.type.value = transaction.type;
      form.elements.category.value = transaction.category;
      form.elements.date.value = transaction.date;
      form.elements.description.value = transaction.description || "";
    } else {
      form.elements.type.value = "expense";
      setDefaultDate();
    }

    if (typeof dialog.showModal === "function") {
      dialog.showModal();
    } else {
      dialog.setAttribute("open", "");
    }
    form.elements.title.focus();
  };

  const closeTransactionForm = () => {
    if (typeof dialog.close === "function") {
      dialog.close();
    } else {
      dialog.removeAttribute("open");
    }
    editingTransactionId = null;
  };

  const saveTransaction = async (event) => {
    event.preventDefault();
    formMessage.hidden = true;
    saveButton.disabled = true;
    saveButton.textContent = editingTransactionId ? "Updating..." : "Saving...";

    const payload = {
      title: form.elements.title.value.trim(),
      amount: form.elements.amount.value,
      type: form.elements.type.value,
      category: form.elements.category.value.trim(),
      date: form.elements.date.value,
      description: form.elements.description.value.trim() || null,
    };

    const requestUrl = editingTransactionId
      ? `${transactionsUrl}/${editingTransactionId}`
      : transactionsUrl;

    try {
      const response = await fetch(requestUrl, {
        method: editingTransactionId ? "PUT" : "POST",
        headers: {
          Accept: "application/json",
          "Content-Type": "application/json",
        },
        body: JSON.stringify(payload),
      });
      await handleApiResponse(response);
      closeTransactionForm();
      await loadTransactions();
    } catch (error) {
      formMessage.textContent = error.message;
      formMessage.hidden = false;
    } finally {
      saveButton.disabled = false;
      saveButton.textContent = editingTransactionId ? "Update Transaction" : "Save Transaction";
    }
  };

  const openBudgetForm = (budget = null) => {
    budgetForm.reset(); editingBudgetId = budget ? budget.id : null;
    document.querySelector("#budget-dialog-title").textContent = budget ? "Edit Budget" : "Add Budget";
    document.querySelector("#save-budget").textContent = budget ? "Update Budget" : "Save Budget";
    if (budget) Object.entries({ budget_name: budget.budget_name, category: budget.category, amount: budget.amount, period: budget.period, start_date: budget.start_date }).forEach(([key, value]) => { budgetForm.elements[key].value = value; });
    else { const d = new Date(); d.setMinutes(d.getMinutes() - d.getTimezoneOffset()); budgetForm.elements.start_date.value = d.toISOString().slice(0, 10); }
    budgetDialog.showModal();
  };
  const closeBudgetForm = () => budgetDialog.close();
  document.querySelector("#add-budget-button")?.addEventListener("click", () => openBudgetForm());
  document.querySelector("#close-budget-dialog").addEventListener("click", closeBudgetForm);
  document.querySelector("#cancel-budget").addEventListener("click", closeBudgetForm);
  budgetList.addEventListener("click", (event) => { const button = event.target.closest("[data-action]"); if (!button) return; const budget = budgets.find((item) => item.id === Number(button.dataset.budgetId)); if (!budget) return; if (button.dataset.action === "edit-budget") openBudgetForm(budget); else if (window.confirm(`Delete “${budget.budget_name}”? This cannot be undone.`)) fetch(`${budgetsUrl}/${budget.id}`, { method: "DELETE", headers: { Accept: "application/json" } }).then(handleApiResponse).then(loadBudgets).catch((error) => { budgetMessage.textContent = error.message; }); });
  budgetForm.addEventListener("submit", async (event) => { event.preventDefault(); const message = document.querySelector("#budget-form-message"); message.hidden = true; const payload = Object.fromEntries(new FormData(budgetForm).entries()); try { const response = await fetch(editingBudgetId ? `${budgetsUrl}/${editingBudgetId}` : budgetsUrl, { method: editingBudgetId ? "PUT" : "POST", headers: { "Content-Type": "application/json", Accept: "application/json" }, body: JSON.stringify(payload) }); await handleApiResponse(response); closeBudgetForm(); await loadBudgets(); } catch (error) { message.textContent = error.message; message.hidden = false; } });

  const openGoalForm = (goal = null) => {
    goalForm.reset(); editingGoalId = goal ? goal.id : null;
    document.querySelector("#goal-dialog-title").textContent = goal ? "Edit Goal" : "Add Goal";
    document.querySelector("#save-goal").textContent = goal ? "Update Goal" : "Save Goal";
    if (goal) Object.entries({ goal_name: goal.goal_name, target_amount: goal.target_amount, current_amount: goal.current_amount, target_date: goal.target_date }).forEach(([key, value]) => { goalForm.elements[key].value = value; });
    goalDialog.showModal();
  };
  const closeGoalForm = () => goalDialog.close();
  const closeContributionForm = () => contributionDialog.close();
  document.querySelector("#add-goal-button")?.addEventListener("click", () => openGoalForm());
  document.querySelector("#close-goal-dialog").addEventListener("click", closeGoalForm);
  document.querySelector("#cancel-goal").addEventListener("click", closeGoalForm);
  document.querySelector("#close-contribution-dialog").addEventListener("click", closeContributionForm);
  document.querySelector("#cancel-contribution").addEventListener("click", closeContributionForm);
  goalsList.addEventListener("click", (event) => {
    const button = event.target.closest("[data-action]"); if (!button) return;
    const goal = goals.find((item) => item.id === Number(button.dataset.goalId)); if (!goal) return;
    if (button.dataset.action === "edit-goal") openGoalForm(goal);
    if (button.dataset.action === "contribute-goal") { contributionGoalId = goal.id; contributionForm.reset(); contributionDialog.showModal(); }
    if (button.dataset.action === "delete-goal" && window.confirm(`Delete “${goal.goal_name}”? This cannot be undone.`)) fetch(`${goalsUrl}/${goal.id}`, { method: "DELETE", headers: { Accept: "application/json" } }).then(handleApiResponse).then(loadGoals).catch((error) => { goalMessage.textContent = error.message; });
  });
  goalForm.addEventListener("submit", async (event) => { event.preventDefault(); const message = document.querySelector("#goal-form-message"); message.hidden = true; try { const response = await fetch(editingGoalId ? `${goalsUrl}/${editingGoalId}` : goalsUrl, { method: editingGoalId ? "PUT" : "POST", headers: { "Content-Type": "application/json", Accept: "application/json" }, body: JSON.stringify(Object.fromEntries(new FormData(goalForm).entries())) }); await handleApiResponse(response); closeGoalForm(); await loadGoals(); } catch (error) { message.textContent = error.message; message.hidden = false; } });
  contributionForm.addEventListener("submit", async (event) => { event.preventDefault(); const message = document.querySelector("#contribution-form-message"); message.hidden = true; try { const response = await fetch(`${goalsUrl}/${contributionGoalId}/contributions`, { method: "POST", headers: { "Content-Type": "application/json", Accept: "application/json" }, body: JSON.stringify(Object.fromEntries(new FormData(contributionForm).entries())) }); await handleApiResponse(response); closeContributionForm(); await loadGoals(); } catch (error) { message.textContent = error.message; message.hidden = false; } });

  const deleteTransaction = async (transaction) => {
    const shouldDelete = window.confirm(`Delete “${transaction.title}”? This cannot be undone.`);
    if (!shouldDelete) {
      return;
    }

    setStatus("Deleting transaction...");
    try {
      const response = await fetch(`${transactionsUrl}/${transaction.id}`, {
        method: "DELETE",
        headers: { Accept: "application/json" },
      });
      await handleApiResponse(response);
      await loadTransactions();
    } catch (error) {
      setStatus(error.message, true);
    }
  };

  document.querySelector("#add-transaction-button")?.addEventListener("click", () => {
    openTransactionForm();
  });

  document.querySelectorAll("[data-open-transaction-form]").forEach((button) => {
    button.addEventListener("click", () => openTransactionForm());
  });

  transactionsBody.addEventListener("click", (event) => {
    const actionButton = event.target.closest("[data-action]");
    if (!actionButton) {
      return;
    }

    const transactionId = Number(actionButton.dataset.transactionId);
    const transaction = transactions.find((item) => item.id === transactionId);
    if (!transaction) {
      return;
    }

    if (actionButton.dataset.action === "edit") {
      openTransactionForm(transaction);
    } else if (actionButton.dataset.action === "delete") {
      deleteTransaction(transaction);
    }
  });

  form.addEventListener("submit", saveTransaction);
  document.querySelector("#close-transaction-dialog").addEventListener("click", closeTransactionForm);
  document.querySelector("#cancel-transaction").addEventListener("click", closeTransactionForm);
  spendingPeriod.addEventListener("change", () => {
    selectedSpendingPeriod = spendingPeriod.value;
    loadSpendingSummary();
  });
  dialog.addEventListener("click", (event) => {
    if (event.target === dialog) {
      closeTransactionForm();
    }
  });

  const sessionUserId = document.body.dataset.userId;
  loadManagedAccounts();
  if (currentRole !== "parent") loadTransactions();
  if (currentRole === "child") document.querySelectorAll("#add-transaction-button, [data-open-transaction-form], #add-budget-button, #add-goal-button").forEach((button) => { button.hidden = true; });
});
