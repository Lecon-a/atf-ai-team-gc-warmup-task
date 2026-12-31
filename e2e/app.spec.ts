import { expect, test, type Page, type Route } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

type Task = { id: string; text: string; done: boolean; dueDate: string | null };
type Role = "owner" | "editor" | "viewer";
type TaskList = { id: string; name: string; openCount: number; role: Role };
type StoredList = {
  id: string;
  name: string;
  ownerAccount: string;
  members: { accountId: string; email: string; role: Exclude<Role, "owner"> }[];
};
type PendingInvitation = {
  id: string;
  token: string;
  listId: string;
  email: string;
  role: Exclude<Role, "owner">;
  expiresAt: string;
};

async function installApiMock(page: Page, failFirstListLoad = false) {
  const lists: StoredList[] = [];
  const tasks = new Map<string, Task[]>();
  const invitations = new Map<string, PendingInvitation>();
  const accountsByEmail = new Map<string, string>();
  const emailsByAccount = new Map<string, string>();
  let nextId = 1;
  let nextAccountId = 1;
  let listFailuresRemaining = failFirstListLoad ? 2 : 0;
  const frontendOrigin = "http://localhost:3000";
  const corsHeaders = {
    "Access-Control-Allow-Origin": frontendOrigin,
    "Access-Control-Allow-Credentials": "true",
    "Access-Control-Allow-Methods": "GET,POST,PATCH,PUT,DELETE,OPTIONS",
    "Access-Control-Allow-Headers": "content-type",
    "Content-Type": "application/json",
    Vary: "Origin",
  };

  const respond = (route: Route, status: number, body: unknown, headers = {}) =>
    route.fulfill({
      status,
      headers: { ...corsHeaders, ...headers },
      body: JSON.stringify(body),
    });

  const roleForAccount = (list: StoredList, accountId: string): Role | null =>
    list.ownerAccount === accountId
      ? "owner"
      : list.members.find((member) => member.accountId === accountId)?.role ?? null;
  const listForAccount = (list: StoredList, accountId: string): TaskList => ({
    id: list.id,
    name: list.name,
    openCount: (tasks.get(list.id) ?? []).filter((task) => !task.done).length,
    role: roleForAccount(list, accountId) ?? "viewer",
  });

  await page.route("**/api/**", async (route) => {
    const request = route.request();
    const method = request.method();
    const path = new URL(request.url()).pathname;
    if (method === "OPTIONS") {
      await route.fulfill({ status: 204, headers: corsHeaders });
      return;
    }

    if (path === "/api/auth/signup" && method === "POST") {
      const body = request.postDataJSON() as { email: string };
      const email = body.email.toLowerCase();
      let accountId = accountsByEmail.get(email);
      if (!accountId) {
        accountId = `account-${nextAccountId++}`;
        accountsByEmail.set(email, accountId);
        emailsByAccount.set(accountId, email);
      }
      await respond(
        route,
        201,
        { user: { id: `user-${accountId}`, email } },
        { "Set-Cookie": `donezo-test=${accountId}; Path=/; HttpOnly; SameSite=Lax` },
      );
      return;
    }

    if (path === "/api/auth/providers" && method === "GET") {
      await respond(route, 200, { providers: [] });
      return;
    }
    if (path === "/api/auth/forgot-password" && method === "POST") {
      await respond(
        route,
        202,
        { message: "If an account exists for this email, reset instructions will be sent." },
      );
      return;
    }
    if (path === "/api/auth/reset-password" && method === "POST") {
      await respond(route, 200, { message: "Password updated successfully." });
      return;
    }

    const publicInvitation = path.match(/^\/api\/invitations\/([^/]+)$/);
    if (publicInvitation && method === "GET") {
      const invitation = invitations.get(decodeURIComponent(publicInvitation[1]));
      const list = invitation && lists.find((entry) => entry.id === invitation.listId);
      if (!invitation || !list) {
        await respond(route, 404, { error: "Invitation not found or expired." });
        return;
      }
      await respond(route, 200, {
        invitation: {
          listName: list.name,
          email: invitation.email,
          role: invitation.role,
          expiresAt: invitation.expiresAt,
        },
      });
      return;
    }

    const accountId = request.headers().cookie?.match(/donezo-test=([^;]+)/)?.[1];
    const hasSession = Boolean(accountId);
    if (!hasSession) {
      await respond(route, 401, { error: "Please sign in to continue." });
      return;
    }

    if (path === "/api/auth/logout" && method === "POST") {
      await respond(
        route,
        200,
        { message: "Signed out successfully." },
        { "Set-Cookie": "donezo-test=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax" },
      );
      return;
    }

    if (path === "/api/lists" && method === "GET") {
      if (listFailuresRemaining > 0) {
        listFailuresRemaining -= 1;
        await respond(route, 503, {
          success: false,
          error: {
            code: "DATABASE_UNAVAILABLE",
            message: "We're having trouble connecting to our database. Please try again shortly.",
          },
        });
        return;
      }
      await respond(
        route,
        200,
        { lists: lists.filter((list) => roleForAccount(list, accountId!) !== null).map((list) => listForAccount(list, accountId!)) },
      );
      return;
    }
    if (path === "/api/lists" && method === "POST") {
      const body = request.postDataJSON() as { name: string };
      const list: StoredList = {
        id: `list-${nextId++}`,
        name: body.name.trim(),
        ownerAccount: accountId!,
        members: [],
      };
      lists.unshift(list);
      tasks.set(list.id, []);
      await respond(route, 201, { list: listForAccount(list, accountId!) });
      return;
    }

    const memberRoute = path.match(/^\/api\/lists\/([^/]+)\/members$/);
    if (memberRoute && method === "GET") {
      const list = lists.find((entry) => entry.id === memberRoute[1]);
      if (!list || list.ownerAccount !== accountId) {
        await respond(route, 404, { error: "List not found." });
        return;
      }
      await respond(route, 200, {
        members: [
          {
            userId: `user-${list.ownerAccount}`,
            email: emailsByAccount.get(list.ownerAccount) ?? "",
            role: "owner",
          },
          ...list.members.map((member) => ({
            userId: `user-${member.accountId}`,
            email: member.email,
            role: member.role,
          })),
        ],
        invitations: [...invitations.values()]
          .filter((invitation) => invitation.listId === list.id)
          .map(({ id, email, role, expiresAt }) => ({ id, email, role, expiresAt })),
      });
      return;
    }

    const invitationCreateRoute = path.match(/^\/api\/lists\/([^/]+)\/invitations$/);
    if (invitationCreateRoute && method === "POST") {
      const list = lists.find((entry) => entry.id === invitationCreateRoute[1]);
      if (!list || list.ownerAccount !== accountId) {
        await respond(route, 404, { error: "List not found." });
        return;
      }
      const body = request.postDataJSON() as {
        email: string;
        role: Exclude<Role, "owner">;
      };
      const token = `invite-${nextId++}`;
      const invitation: PendingInvitation = {
        id: `pending-${nextId++}`,
        token,
        listId: list.id,
        email: body.email.toLowerCase(),
        role: body.role,
        expiresAt: new Date(Date.now() + 72 * 60 * 60 * 1000).toISOString(),
      };
      invitations.set(token, invitation);
      await respond(route, 201, {
        invitation: {
          id: invitation.id,
          email: invitation.email,
          role: invitation.role,
          expiresAt: invitation.expiresAt,
          acceptUrl: `${frontendOrigin}/accept-invitation?token=${token}`,
        },
      });
      return;
    }

    const cancelInvitationRoute = path.match(
      /^\/api\/lists\/([^/]+)\/invitations\/([^/]+)$/,
    );
    if (cancelInvitationRoute && method === "DELETE") {
      const list = lists.find((entry) => entry.id === cancelInvitationRoute[1]);
      const invitation = [...invitations.entries()].find(
        ([, entry]) => entry.id === cancelInvitationRoute[2],
      );
      if (!list || list.ownerAccount !== accountId || !invitation) {
        await respond(route, 404, { error: "Invitation not found." });
        return;
      }
      invitations.delete(invitation[0]);
      await respond(route, 200, { message: "Invitation cancelled." });
      return;
    }

    const memberActionRoute = path.match(
      /^\/api\/lists\/([^/]+)\/members\/([^/]+)$/,
    );
    if (memberActionRoute && (method === "PATCH" || method === "DELETE")) {
      const list = lists.find((entry) => entry.id === memberActionRoute[1]);
      const member = list?.members.find(
        (entry) => `user-${entry.accountId}` === memberActionRoute[2],
      );
      if (!list || list.ownerAccount !== accountId || !member) {
        await respond(route, 404, { error: "Member not found." });
        return;
      }
      if (method === "PATCH") {
        member.role = (request.postDataJSON() as { role: Exclude<Role, "owner"> }).role;
        await respond(route, 200, { message: "Member role updated." });
      } else {
        list.members = list.members.filter((entry) => entry !== member);
        await respond(route, 200, { message: "Member removed." });
      }
      return;
    }

    if (path === "/api/invitations/accept" && method === "POST") {
      const token = (request.postDataJSON() as { token: string }).token;
      const invitation = invitations.get(token);
      const email = emailsByAccount.get(accountId!);
      if (!invitation || invitation.email !== email) {
        await respond(route, 403, { error: "Sign in with the invited email address." });
        return;
      }
      const list = lists.find((entry) => entry.id === invitation.listId);
      if (!list) {
        await respond(route, 410, { error: "The shared list no longer exists." });
        return;
      }
      list.members.push({ accountId: accountId!, email: email!, role: invitation.role });
      invitations.delete(token);
      await respond(route, 200, { list: listForAccount(list, accountId!) });
      return;
    }

    const orderRoute = path.match(/^\/api\/lists\/([^/]+)\/items\/order$/);
    if (orderRoute && method === "PUT") {
      const listTasks = tasks.get(orderRoute[1]);
      const itemIds = (request.postDataJSON() as { itemIds: string[] }).itemIds;
      if (!listTasks || itemIds.length !== listTasks.length) {
        await respond(route, 400, { error: "The ordered item IDs must match this list's tasks." });
        return;
      }
      const orderedTasks = itemIds.map((id) => listTasks.find((item) => item.id === id));
      if (orderedTasks.includes(undefined)) {
        await respond(route, 400, { error: "The ordered item IDs must match this list's tasks." });
        return;
      }
      tasks.set(
        orderRoute[1],
        orderedTasks.filter((item): item is Task => item !== undefined),
      );
      await respond(route, 200, { message: "Task order saved." });
      return;
    }

    const listRoute = path.match(/^\/api\/lists\/([^/]+)$/);
    if (listRoute && method === "PATCH") {
      const list = lists.find((entry) => entry.id === listRoute[1]);
      if (!list || list.ownerAccount !== accountId) {
        await respond(route, 404, { error: "List not found." });
        return;
      }
      list.name = (request.postDataJSON() as { name: string }).name;
      await respond(route, 200, { list: listForAccount(list, accountId!) });
      return;
    }
    if (listRoute && method === "DELETE") {
      const listIndex = lists.findIndex(
        (entry) => entry.id === listRoute[1] && entry.ownerAccount === accountId,
      );
      if (listIndex >= 0) lists.splice(listIndex, 1);
      tasks.delete(listRoute[1]);
      await respond(route, 200, { message: "List deleted." });
      return;
    }

    const completedRoute = path.match(/^\/api\/lists\/([^/]+)\/items\/completed$/);
    if (completedRoute && method === "DELETE") {
      const listTasks = tasks.get(completedRoute[1]);
      const list = lists.find((entry) => entry.id === completedRoute[1]);
      if (!listTasks || !list) {
        await respond(route, 404, { error: "List not found." });
        return;
      }
      const openTasks = listTasks.filter((item) => !item.done);
      const deletedCount = listTasks.length - openTasks.length;
      tasks.set(completedRoute[1], openTasks);
      await respond(route, 200, { deletedCount });
      return;
    }

    const itemRoute = path.match(/^\/api\/lists\/([^/]+)\/items(?:\/([^/]+))?$/);
    if (itemRoute) {
      const [, listId, itemId] = itemRoute;
      const listTasks = tasks.get(listId);
      const list = lists.find((entry) => entry.id === listId);
      if (!list || !listTasks) {
        await respond(route, 404, { error: "List not found." });
        return;
      }

      if (method === "GET" && !itemId) {
        await respond(route, 200, { items: listTasks });
        return;
      }
      if (method === "POST" && !itemId) {
        const body = request.postDataJSON() as { text: string; dueDate: string | null };
        const item = {
          id: `task-${nextId++}`,
          text: body.text.trim(),
          done: false,
          dueDate: body.dueDate,
        };
        listTasks.push(item);
        await respond(route, 201, { item });
        return;
      }
      const itemIndex = listTasks.findIndex((entry) => entry.id === itemId);
      if (itemIndex < 0) {
        await respond(route, 404, { error: "Item not found." });
        return;
      }
      if (method === "PATCH") {
        Object.assign(listTasks[itemIndex], request.postDataJSON());
        await respond(route, 200, { item: listTasks[itemIndex] });
        return;
      }
      if (method === "DELETE") {
        listTasks.splice(itemIndex, 1);
        await respond(route, 200, { message: "Item deleted." });
        return;
      }
    }

    await respond(route, 404, { error: "The requested resource was not found." });
  });

}

test("due dates can be edited and task order persists with accessible controls", async ({
  page,
}) => {
  await installApiMock(page);
  await page.goto("/signup");
  await page.getByLabel("Email address").fill("person@example.com");
  await page.getByLabel("Password").fill("password-for-e2e");
  await page.getByRole("button", { name: "Create account" }).click();
  await page.getByRole("textbox", { name: "New list name" }).fill("Planning");
  await page.getByRole("button", { name: "Create list" }).click();

  await page.getByRole("textbox", { name: "New task" }).fill("First task");
  await page.getByLabel("Task due date").fill("2099-06-15");
  await page.getByRole("button", { name: "Add task" }).click();
  await expect(page.getByText("First task")).toBeVisible();
  await page.getByRole("textbox", { name: "New task" }).fill("Second task");
  await page.getByRole("button", { name: "Add task" }).click();
  await expect(page.getByRole("button", { name: "Move First task down" })).toBeEnabled();
  await page.getByRole("button", { name: "Move First task down" }).click();

  const taskRows = page.locator("ul li");
  await expect(taskRows.nth(0).getByText("Second task")).toBeVisible();
  await expect(page.getByText("Due 2099-06-15")).toBeVisible();
  await page.getByRole("button", { name: "Edit First task" }).click();
  await page.getByLabel("Edit task due date").fill("2099-07-01");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("Due 2099-07-01")).toBeVisible();

  await page.reload();
  await expect(page.locator("ul li").nth(0).getByText("Second task")).toBeVisible();
  await expect(page.getByText("Due 2099-07-01")).toBeVisible();
});

test("search, sorting, overdue filter, and confirmed bulk clear work together", async ({ page }) => {
  await installApiMock(page);
  page.on("dialog", (dialog) => dialog.accept());
  await page.goto("/signup");
  await page.getByLabel("Email address").fill("person@example.com");
  await page.getByLabel("Password").fill("password-for-e2e");
  await page.getByRole("button", { name: "Create account" }).click();
  await page.getByRole("textbox", { name: "New list name" }).fill("Tasks");
  await page.getByRole("button", { name: "Create list" }).click();

  await page.getByRole("textbox", { name: "New task" }).fill("Zebra task");
  await page.getByLabel("Task due date").fill("2000-01-01");
  await page.getByRole("button", { name: "Add task" }).click();
  await expect(page.getByText("Zebra task")).toBeVisible();
  await page.getByRole("textbox", { name: "New task" }).fill("Alpha task");
  await page.getByRole("button", { name: "Add task" }).click();
  await expect(page.getByText("Alpha task")).toBeVisible();

  await page.getByRole("textbox", { name: "Search tasks" }).fill("zEB");
  await expect(page.locator("ul li")).toHaveCount(1);
  await page.getByRole("textbox", { name: "Search tasks" }).clear();
  await page.getByLabel("Sort tasks").selectOption("alphabetical");
  await expect(page.locator("ul li").nth(0).getByText("Alpha task")).toBeVisible();
  await page.getByLabel("Sort tasks").selectOption("dueDate");
  await expect(page.locator("ul li").nth(0).getByText("Zebra task")).toBeVisible();
  await page.getByRole("button", { name: "overdue" }).click();
  await expect(page.locator("ul li")).toHaveCount(1);
  await expect(page.getByText("Overdue · 2000-01-01")).toBeVisible();

  await page.getByRole("button", { name: "all" }).click();
  await page.getByLabel("Sort tasks").selectOption("manual");
  await page.getByRole("checkbox", { name: "Mark Zebra task as done" }).click();
  await page.getByRole("checkbox", { name: "Mark Alpha task as done" }).click();
  await page.getByRole("button", { name: "Clear completed (2)" }).click();
  await expect(page.getByText("Nothing here yet")).toBeVisible();
});

test("list progress metrics update and theme preference survives refresh", async ({ page }) => {
  await installApiMock(page);
  await page.goto("/signup");
  await page.getByLabel("Email address").fill("person@example.com");
  await page.getByLabel("Password").fill("password-for-e2e");
  await page.getByRole("button", { name: "Create account" }).click();
  await page.getByRole("textbox", { name: "New list name" }).fill("Today");
  await page.getByRole("button", { name: "Create list" }).click();

  const progress = page.getByRole("progressbar", { name: "List completion" });
  await expect(progress).toHaveAttribute("aria-valuenow", "0");
  await page.getByRole("textbox", { name: "New task" }).fill("Focus task");
  await page.getByRole("button", { name: "Add task" }).click();
  await expect(progress).toHaveAttribute("aria-valuenow", "0");
  await page.getByRole("checkbox", { name: "Mark Focus task as done" }).click();
  await expect(progress).toHaveAttribute("aria-valuenow", "100");

  await page.getByRole("button", { name: "Switch to dark theme" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await expect(page.locator("header")).toHaveCSS("background-color", "rgb(30, 41, 59)");
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await expect(page.getByRole("button", { name: "Switch to light theme" })).toBeVisible();
});

test("signup and task workspace have no common WCAG A/AA violations", async ({ page }) => {
  await installApiMock(page);
  await page.goto("/signup");
  const signupAudit = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(signupAudit.violations).toEqual([]);

  await page.getByLabel("Email address").fill("person@example.com");
  await page.getByLabel("Password").fill("password-for-e2e");
  await page.getByRole("button", { name: "Create account" }).click();
  await page.getByRole("textbox", { name: "New list name" }).fill("Accessibility");
  await page.getByRole("button", { name: "Create list" }).click();
  await page.getByRole("textbox", { name: "New task" }).fill("Accessible task");
  await page.getByRole("button", { name: "Add task" }).click();
  await expect(page.getByText("Accessible task")).toBeVisible();
  await page.getByRole("textbox", { name: "New task" }).fill("Keyboard task");
  await page.getByRole("button", { name: "Add task" }).click();
  await expect(page.getByText("Keyboard task")).toBeVisible();
  const moveTaskDown = page.getByRole("button", { name: "Move Accessible task down" });
  await moveTaskDown.focus();
  await expect(moveTaskDown).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.locator("ul li").nth(0).getByText("Keyboard task")).toBeVisible();
  await page.setViewportSize({ width: 320, height: 812 });
  const documentWidth = await page.evaluate(() => document.documentElement.scrollWidth);
  expect(documentWidth).toBeLessThanOrEqual(320);

  const workspaceAudit = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(workspaceAudit.violations).toEqual([]);
  await page.getByRole("button", { name: "Switch to dark theme" }).click();
  const darkAudit = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(darkAudit.violations).toEqual([]);
});

test("password recovery request and reset forms report success", async ({ page }) => {
  await installApiMock(page);
  await page.goto("/login");
  await expect(page.getByRole("link", { name: "Forgot password?" })).toBeVisible();
  await page.goto("/forgot-password");
  await page.waitForLoadState("networkidle");
  const emailInput = page.getByLabel("Email address");
  await emailInput.fill("person@example.com");
  await expect(emailInput).toHaveValue("person@example.com");
  expect(await emailInput.evaluate((input: HTMLInputElement) => input.validity.valid)).toBe(true);
  const request = page.waitForRequest((entry) =>
    entry.url().includes("/api/auth/forgot-password"),
  );
  await page.getByRole("button", { name: "Send reset link" }).click();
  await request;
  await expect(
    page.getByRole("status").filter({ hasText: "If an account exists" }),
  ).toBeVisible();

  await page.goto("/reset-password?token=one-time-token");
  await page.getByRole("textbox", { name: "New password", exact: true }).fill("replacement-password");
  await page
    .getByRole("textbox", { name: "Confirm new password", exact: true })
    .fill("replacement-password");
  await page.getByRole("button", { name: "Update password" }).click();
  await expect(page.getByRole("status").filter({ hasText: "Password updated" })).toBeVisible();
});

test("registration, task/list management, refresh, logout, and anonymous isolation", async ({
  page,
  browser,
}) => {
  await installApiMock(page);
  page.on("dialog", (dialog) => dialog.accept());
  await page.goto("/signup");
  await page.getByLabel("Email address").fill("person@example.com");
  await page.getByLabel("Password").fill("password-for-e2e");
  await page.getByRole("button", { name: "Create account" }).click();

  await expect(page.getByRole("heading", { name: "Start with a list" })).toBeVisible();
  await page.getByRole("textbox", { name: "New list name" }).fill("Work");
  await page.getByRole("button", { name: "Create list" }).click();
  await expect(page.getByRole("heading", { name: "Work" })).toBeVisible();

  await page.getByRole("textbox", { name: "New task" }).fill("Prepare report");
  await page.getByRole("button", { name: "Add task" }).click();
  await expect(page.getByText("Prepare report")).toBeVisible();
  await page.getByRole("button", { name: "Edit Prepare report" }).click();
  await page.getByRole("textbox", { name: "Edit task text" }).fill("Finish report");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("Finish report")).toBeVisible();

  await page.getByRole("checkbox", { name: "Mark Finish report as done" }).click();
  await expect(page.getByRole("checkbox", { name: "Mark Finish report as open" })).toBeChecked();
  await page.getByRole("checkbox", { name: "Mark Finish report as open" }).click();
  await expect(page.getByRole("checkbox", { name: "Mark Finish report as done" })).not.toBeChecked();
  await page.getByRole("button", { name: "Delete Finish report" }).click();
  await expect(page.getByText("Nothing here yet")).toBeVisible();

  await page.getByRole("button", { name: "Rename" }).click();
  await page.getByRole("textbox", { name: "Renamed list" }).fill("Personal");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("heading", { name: "Personal" })).toBeVisible();
  await page.reload();
  await expect(page.getByRole("heading", { name: "Personal" })).toBeVisible();

  await page.getByRole("button", { name: /Sign out/ }).click();
  await expect(page.getByRole("heading", { name: "Welcome back" })).toBeVisible();
  const secondAccount = await browser.newPage();
  await secondAccount.route("**/api/**", (route) =>
    route.fulfill({
      status: 401,
      headers: {
        "Access-Control-Allow-Origin": "http://localhost:3000",
        "Access-Control-Allow-Credentials": "true",
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ error: "Please sign in to continue." }),
    }),
  );
  await secondAccount.goto("/");
  await expect(secondAccount.getByRole("heading", { name: "Welcome back" })).toBeVisible();
  await secondAccount.close();
});

test("workspace can retry after a temporary database outage", async ({ page }) => {
  await installApiMock(page, true);
  await page.goto("/signup");
  await page.getByLabel("Email address").fill("retry@example.com");
  await page.getByLabel("Password").fill("password-for-e2e");
  await page.getByRole("button", { name: "Create account" }).click();

  await expect(
    page.getByText("We're having trouble connecting to our database. Please try again shortly."),
  ).toBeVisible();
  await page.getByRole("button", { name: "Retry" }).click();
  await expect(page.getByRole("textbox", { name: "New list name" })).toBeVisible();
});

test("list invitations are email-bound and viewer access stays read-only", async ({ page }) => {
  await installApiMock(page);
  await page.goto("/signup");
  await page.getByLabel("Email address").fill("person@example.com");
  await page.getByLabel("Password").fill("password-for-e2e");
  await page.getByRole("button", { name: "Create account" }).click();
  await page.getByRole("textbox", { name: "New list name" }).fill("Shared plans");
  await page.getByRole("button", { name: "Create list" }).click();
  await page.getByRole("textbox", { name: "New task" }).fill("Review proposal");
  await page.getByRole("button", { name: "Add task" }).click();

  await page.getByRole("button", { name: "Share", exact: true }).click();
  await page.getByLabel("Email address", { exact: true }).fill("viewer@example.com");
  await page.getByLabel("Access level").selectOption("viewer");
  await page.getByRole("button", { name: "Create invitation link" }).click();
  const invitationUrl = await page.getByLabel("Invitation link").inputValue();
  const invitationPath = new URL(invitationUrl).pathname + new URL(invitationUrl).search;
  await page.getByRole("button", { name: /Sign out/ }).click();

  await page.goto(`/signup?next=${encodeURIComponent(invitationPath)}`);
  await page.getByLabel("Email address").fill("viewer@example.com");
  await page.getByLabel("Password").fill("password-for-e2e");
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page).toHaveURL(/\/accept-invitation$/);
  await expect(page.getByText("Shared plans", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Accept invitation" }).click();
  await expect(page.getByRole("status").filter({ hasText: "Invitation accepted" })).toBeVisible();
  await page.getByRole("link", { name: "Open workspace" }).click();

  await expect(page.getByRole("heading", { name: "Shared plans" })).toBeVisible();
  await expect(page.getByText("viewer", { exact: true })).toBeVisible();
  await expect(page.getByText("Review proposal")).toBeVisible();
  await expect(page.getByRole("textbox", { name: "New task" })).toHaveCount(0);
  await expect(page.getByRole("checkbox", { name: "Mark Review proposal as done" })).toBeDisabled();
  await expect(page.getByRole("button", { name: "Edit Review proposal" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Delete Review proposal" })).toHaveCount(0);
});

test("token-bearing pages clear URL tokens and suppress referrers", async ({ page }) => {
  const response = await page.goto("/reset-password?token=reset-e2e-secret");
  expect(response?.headers()["referrer-policy"]).toBe("no-referrer");
  await expect(page).toHaveURL(/\/reset-password$/);
  await expect(page.getByRole("heading", { name: "Choose a new password" })).toBeVisible();
});

test("authentication rejects encoded external redirect targets", async ({ page }) => {
  await installApiMock(page);
  const unsafeDestination = encodeURIComponent("/\\outside.example");
  await page.goto(`/signup?next=${unsafeDestination}`);
  await page.getByLabel("Email address").fill("person@example.com");
  await page.getByLabel("Password").fill("password-for-e2e");
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page).toHaveURL("http://localhost:3000/");
});
