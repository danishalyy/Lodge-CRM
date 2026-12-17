const fs = require("node:fs"),
  path = require("node:path"),
  { spawn } = require("node:child_process"),
  assert = require("node:assert/strict");
const root = path.resolve(__dirname, "..");
if (!process.env.SAFARIOS_QA_CONFIG)
  throw Error(
    "Set SAFARIOS_QA_CONFIG to a private disposable-stack configuration file",
  );
const c = JSON.parse(fs.readFileSync(process.env.SAFARIOS_QA_CONFIG));
if (
  c.disposable !== true ||
  !["127.0.0.1", "localhost"].includes(new URL(c.base).hostname) ||
  !/@example\.(com|test)$/.test(c.email)
)
  throw Error(
    "Live mutations require an explicitly disposable, local stack and synthetic account",
  );
const out = path.dirname(process.env.SAFARIOS_QA_CONFIG);
const run = Date.now().toString();
const tomorrow = new Date(Date.now() + 86400000).toISOString().slice(0, 10),
  departure = new Date(Date.now() + 3 * 86400000).toISOString().slice(0, 10);
const { chromium } = require(root + "/e2e/node_modules/playwright-core");

const web = root + "/apps/web";
const delay = (ms) => new Promise((r) => setTimeout(r, ms));
(async () => {
  fs.cpSync(web + "/.next/static", web + "/.next/standalone/.next/static", {
    recursive: true,
  });
  fs.cpSync(web + "/public", web + "/.next/standalone/public", {
    recursive: true,
  });
  const log = fs.openSync(out + "/web-runtime.log", "w");
  const server = spawn(
    process.execPath,
    [web + "/.next/standalone/server.js"],
    {
      env: {
        ...process.env,
        PORT: new URL(c.base).port,
        HOSTNAME: "127.0.0.1",
      },
      stdio: ["ignore", log, log],
    },
  );
  const browser = await chromium.launch({
    headless: true,
    args: ["--no-sandbox", "--disable-dev-shm-usage", "--no-proxy-server"],
  });
  const context = await browser.newContext();
  const page = await context.newPage();
  page.setDefaultTimeout(15000);
  const failures = [],
    responses = [],
    errors = [],
    results = [],
    createdIds = {};
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("response", async (r) => {
    if (new URL(r.url()).pathname.startsWith("/api/")) {
      const row = {
        method: r.request().method(),
        path: new URL(r.url()).pathname,
        status: r.status(),
      };
      responses.push(row);
      if (r.status() >= 400)
        failures.push({ ...row, body: (await r.text()).slice(0, 400) });
    }
  });
  try {
    for (let i = 0; i < 100; i++) {
      try {
        if ((await fetch(c.base + "/login")).ok) break;
      } catch {}
      await delay(100);
    }
    const mailStart = fs.existsSync(c.mailbox)
      ? JSON.parse(fs.readFileSync(c.mailbox)).length
      : 0;
    await page.goto(c.base + "/login");
    await page.getByLabel("Email", { exact: true }).fill(c.email);
    await page.getByLabel("Password", { exact: true }).fill(c.password);
    await page.getByRole("button", { name: "Sign in", exact: true }).click();
    await page.getByLabel("Email sign-in code", { exact: true }).waitFor();
    let code;
    for (let i = 0; i < 100; i++) {
      try {
        const mail = JSON.parse(fs.readFileSync(c.mailbox));
        code = mail
          .slice(mailStart)
          .filter((m) => m.to === c.email)
          .at(-1)
          ?.body.match(/code is (\d{6})/)?.[1];
        if (code) break;
      } catch {}
      await delay(300);
    }
    assert.ok(code, "Real SMTP worker must deliver the email code");
    await page.getByLabel("Email sign-in code", { exact: true }).fill(code);
    await page
      .getByRole("button", { name: "Verify and sign in", exact: true })
      .click();
    await page.waitForURL("**/dashboard");
    const me = await (
      await context.request.get(c.base + "/api/v1/auth/me")
    ).json();
    assert.ok(
      me.memberships.some(
        (m) =>
          m.lodge_id === c.lodge && m.lodge_name.startsWith("Disposable QA"),
      ),
      "Refuse mutations outside the disposable lodge",
    );
    results.push("password + actual SMTP email OTP + dashboard");
    await page.evaluate(
      ({ user, lodge }) =>
        localStorage.setItem(`safarios-tour:${user}:${lodge}`, "done"),
      c,
    );
    const routes = [
      "dashboard",
      "guests",
      "stays",
      "rooms",
      "requests",
      "feedback",
      "staff",
      "hr",
      "roles",
      "departments",
      "tasks",
      "housekeeping",
      "maintenance",
      "food-beverage",
      "activities",
      "transfers",
      "fleet",
      "fuel",
      "wildlife",
      "ranger",
      "reports",
      "memory",
      "lodge-ai",
      "notifications",
      "settings",
    ];
    for (const route of routes) {
      const start = failures.length;
      await page.goto(c.base + "/" + route);
      await page.locator("main h1").first().waitFor();
      await delay(400);
      const heading = await page.locator("main h1").first().innerText();
      results.push({ route, heading, errors: failures.slice(start) });
    }
    async function create(route, open, fields, submit) {
      console.log("Creating", route);
      await page.goto(c.base + "/" + route);
      await page
        .getByRole("button", { name: open, exact: true })
        .first()
        .click();
      const dialog = page.getByRole("dialog");
      await dialog.waitFor();
      for (const [label, value] of Object.entries(fields)) {
        const input = dialog.getByLabel(label, { exact: true });
        if (value && typeof value === "object" && value.filePath)
          await input.setInputFiles(value.filePath);
        else if (typeof value === "boolean") await input.setChecked(value);
        else if (await input.evaluate((e) => e.tagName === "SELECT"))
          await input.selectOption(value);
        else await input.fill(value);
      }
      for (const select of await dialog.locator("select[required]").all()) {
        if (!(await select.inputValue())) {
          const first = select
            .locator('option:not([value=""]):not([disabled])')
            .first();
          await first.waitFor({ state: "attached" });
          await select.selectOption(await first.getAttribute("value"));
        }
      }
      if (route === "stays") {
        await dialog
          .getByLabel("Room / unit", { exact: true })
          .selectOption(createdIds.rooms);
        await dialog
          .getByLabel("Guest", { exact: true })
          .selectOption(createdIds.guests);
      }
      const write = page.waitForResponse(
        (r) =>
          r.request().method() === "POST" &&
          new URL(r.url()).pathname.startsWith("/api/v1/lodges/"),
      );
      const before = responses.length;
      await dialog.getByRole("button", { name: submit, exact: true }).click();
      const saved = await write;
      assert.ok(
        saved.status() < 300,
        `Create ${route} returned ${saved.status()}`,
      );
      createdIds[route] = (await saved.json()).id;
      await dialog.waitFor({ state: "hidden" });
      const writes = responses.slice(before).filter((x) => x.method === "POST");
      assert.ok(writes.length && writes.every((x) => x.status < 300));
      results.push({ created: route, writes });
    }
    for (const args of [
      [
        "rooms",
        "Add room",
        { Name: "QA Suite " + run, Type: "Suite" },
        "Create unit",
      ],
      [
        "guests",
        "Add guest",
        {
          "First name": "QA",
          "Last name": "Traveller",
          Email: "qa-guest-" + run + "@example.com",
          Phone: "+27110000000",
        },
        "Create guest",
      ],
      [
        "departments",
        "Add department",
        {
          "Department name": "QA Operations " + run,
          Description: "Synthetic acceptance department",
        },
        "Create department",
      ],
      [
        "staff",
        "Add staff member",
        { "Full name": "QA Team Member " + run, "Invite to SafariOS": false },
        "Create staff profile",
      ],
      [
        "tasks",
        "Add task",
        { Title: "QA pump inspection", Description: "Synthetic workflow" },
        "Create task",
      ],
      [
        "maintenance",
        "Report a problem",
        {
          Title: "QA maintenance check",
          Description: "Synthetic maintenance workflow",
        },
        "Create ticket",
      ],
      [
        "stays",
        "Add stay",
        { "Arrival date": tomorrow, "Departure date": departure },
        "Create stay",
      ],
      [
        "requests",
        "Add request",
        {
          "Request type": { label: "Housekeeping" },
          Description: "QA guest towel request",
        },
        "Create request",
      ],
      [
        "food-beverage",
        "Add meal service",
        { Name: "QA dinner", "Date & time": tomorrow + "T18:00" },
        "Schedule",
      ],
      [
        "activities",
        "Add activity",
        {
          Title: "QA morning drive",
          Starts: tomorrow + "T08:00",
          Ends: tomorrow + "T10:00",
        },
        "Schedule activity",
      ],
      [
        "fleet",
        "Add vehicle",
        { Registration: "QA-" + run, "Internal name": "QA Safari Vehicle" },
        "Create vehicle",
      ],
      [
        "fuel",
        "Add fuel record",
        { Litres: "10", "Odometer (km)": "20" },
        "Save fuel record",
      ],
      [
        "housekeeping",
        "Add cleaning job",
        { Notes: "Synthetic cleaning job" },
        "Create job",
      ],
      [
        "feedback",
        "Add feedback",
        { Comments: "Synthetic feedback" },
        "Save feedback",
      ],
      [
        "wildlife",
        "Record sighting",
        {
          Species: "Elephant",
          Photo: { filePath: c.photo },
          "Observed at": new Date(Date.now() - 60000)
            .toISOString()
            .slice(0, 16),
        },
        "Save sighting",
      ],
      [
        "transfers",
        "Add transfer",
        {
          Starts: tomorrow + "T12:00",
          "Expected end": tomorrow + "T13:00",
          "Pickup location": "QA Reception",
          "Drop-off location": "QA Gate",
        },
        "Schedule transfer",
      ],
    ]) {
      try {
        await create(...args);
      } catch (e) {
        results.push({ failedCreate: args[0], error: e.message });
        await page.screenshot({ path: out + "/failed-" + args[0] + ".png" });
      }
    }
    // The inviter never supplies a password. A second browser follows the actual
    // captured invitation, chooses a password, then signs in using delivered OTP.
    const invitationStart = fs.existsSync(c.mailbox)
      ? JSON.parse(fs.readFileSync(c.mailbox)).length
      : 0;
    const staffEmail = `qa-login-${run}@example.com`;
    await create(
      "staff",
      "Add staff member",
      { "Full name": "QA Login Tester " + run, Email: staffEmail },
      "Create and invite",
    );
    async function delivered(after, destination, pattern) {
      for (let attempt = 0; attempt < 150; attempt++) {
        try {
          const mail = JSON.parse(fs.readFileSync(c.mailbox))
            .slice(after)
            .filter((m) => m.to === destination);
          const found = mail
            .map((m) => m.body.match(pattern)?.[1])
            .find(Boolean);
          if (found) return found;
        } catch {}
        await delay(300);
      }
      throw Error(
        "The real worker did not deliver the expected synthetic email",
      );
    }
    const link = await delivered(
      invitationStart,
      staffEmail,
      /(https?:\/\/[^\s]+\/activate#token=[^\s]+)/,
    );
    assert.equal(new URL(link).origin, c.base);
    const staffContext = await browser.newContext(),
      staffPage = await staffContext.newPage();
    staffPage.setDefaultTimeout(15000);
    staffPage.on("pageerror", (error) => errors.push(error.message));
    try {
      const chosenPassword = require("node:crypto")
        .randomBytes(24)
        .toString("base64url");
      await staffPage.goto(link);
      await staffPage
        .getByLabel("New password", { exact: true })
        .fill(chosenPassword);
      await staffPage
        .getByLabel("Confirm password", { exact: true })
        .fill(chosenPassword);
      await staffPage
        .getByRole("button", { name: "Activate my account", exact: true })
        .click();
      await staffPage.waitForURL("**/tasks");
      const identity = await (
        await staffContext.request.get(c.base + "/api/v1/auth/me")
      ).json();
      assert.equal(identity.is_super_admin, false);
      assert.equal(identity.memberships[0].role_key, "general_staff");
      assert.equal(
        (
          await staffContext.request.get(c.base + "/api/v1/platform/lodges")
        ).status(),
        403,
      );
      await staffPage.getByRole("button", { name: "Skip tour", exact: true }).click();
      await staffPage
        .locator('summary[aria-label="Account menu"]:visible')
        .first()
        .click();
      await staffPage
        .getByRole("button", { name: "Sign out", exact: true })
        .click();
      await staffPage.waitForURL("**/login");
      const beforeCode = JSON.parse(fs.readFileSync(c.mailbox)).length;
      await staffPage.getByLabel("Email", { exact: true }).fill(staffEmail);
      await staffPage
        .getByLabel("Password", { exact: true })
        .fill(chosenPassword);
      await staffPage
        .getByRole("button", { name: "Sign in", exact: true })
        .click();
      await staffPage
        .getByLabel("Email sign-in code", { exact: true })
        .waitFor();
      const proof = await delivered(beforeCode, staffEmail, /code is (\d{6})/);
      await staffPage
        .getByLabel("Email sign-in code", { exact: true })
        .fill(proof);
      await staffPage
        .getByRole("button", { name: "Verify and sign in", exact: true })
        .click();
      await staffPage.waitForURL("**/tasks");
      results.push(
        "Staff invitation delivered, owner-chosen password activated, platform access denied, password + delivered email OTP sign-in passed",
      );
      const title = "Inspect water supply " + run;
      const unrelated = createdIds.tasks;
      await create(
        "tasks",
        "Add task",
        { Title: title, "Assign staff": createdIds.staff },
        "Create task",
      );
      const tasksUrl = c.base + "/api/v1/lodges/" + c.lodge + "/tasks";
      async function readTasks(session) {
        const response = await session.request.get(tasksUrl);
        assert.equal(response.status(), 200);
        return response.json();
      }
      const assigned = await readTasks(staffContext);
      assert.ok(!assigned.some((t) => t.id === unrelated));
      const task = assigned.find((t) => t.id === createdIds.tasks);
      assert.equal(task?.assigned_staff_id, createdIds.staff);
      assert.equal(task.status, "assigned");
      const inbox = await staffContext.request.get(
        c.base + "/api/v1/lodges/" + c.lodge + "/notifications",
      );
      assert.equal(inbox.status(), 200);
      assert.ok(
        (await inbox.json()).some(
          (n) => n.type === "task.assigned" && n.resource_id === task.id,
        ),
      );
      await staffPage.reload();
      await staffPage.getByText(title, { exact: true }).first().waitFor();
      for (const [action, status] of [
        ["Accept task", "accepted"],
        ["Start", "started"],
        ["Mark done", "completed"],
      ]) {
        const [saved] = await Promise.all([
          staffPage.waitForResponse(
            (r) =>
              r.request().method() === "PATCH" &&
              r.url() === tasksUrl + "/" + task.id,
          ),
          staffPage.getByRole("button", { name: action, exact: true }).click(),
        ]);
        assert.equal(saved.status(), 200, action);
        const current = (await readTasks(context)).find(
          (t) => t.id === task.id,
        );
        assert.equal(current?.status, status, action);
      }
      await page.reload();
      const completed = page.getByRole("row").filter({ hasText: title });
      await completed.getByText("Completed", { exact: true }).waitFor();
      await completed.getByRole("button", { name: title, exact: true }).click();
      await page.getByRole("heading", { name: "Task history" }).waitFor();
      const history = await context.request.get(
        tasksUrl + "/" + task.id + "/history",
      );
      assert.equal(history.status(), 200);
      assert.deepEqual(
        (await history.json()).items.map((item) => item.after.status),
        ["assigned", "accepted", "started", "completed"],
      );
      results.push(
        "New staff received only assigned work, accepted, started and completed it; admin verified each change and opened history",
      );
    } finally {
      await staffContext.close();
    }
    await require("./lodge-onboarding.cjs")({ browser, config: c, results });
    const timings = [];
    const paths = ["rooms", "guests", "stays", "tasks", "maintenance"];
    await Promise.all(
      Array.from({ length: 4 }, async (_, worker) => {
        for (let i = 0; i < 10; i++) {
          const started = performance.now();
          const r = await context.request.get(
            c.base +
              `/api/v1/lodges/${c.lodge}/${paths[(worker + i) % paths.length]}`,
          );
          assert.equal(r.status(), 200);
          timings.push(performance.now() - started);
        }
      }),
    );
    timings.sort((a, b) => a - b);
    results.push({
      performance_smoke: {
        requests: timings.length,
        concurrency: 4,
        p50_ms: Math.round(timings[Math.floor(timings.length * 0.5)]),
        p95_ms: Math.round(timings[Math.floor(timings.length * 0.95)]),
      },
    });
    await page.goto(c.base + "/guests");
    for (const width of [375, 768, 1366, 1440])
      for (const theme of ["dark", "light"]) {
        await page.setViewportSize({ width, height: 1000 });
        await page.evaluate(
          (theme) => (document.documentElement.dataset.theme = theme),
          theme,
        );
        assert.ok(
          await page.evaluate(
            () => document.documentElement.scrollWidth <= innerWidth,
          ),
          `Live guest layout overflow ${width}/${theme}`,
        );
      }
    results.push("Live guest layout fits four widths in both themes");
    const unexpected = failures.filter(
      (f) =>
        !(
          f.path.endsWith("/ranger/today") &&
          f.status === 409 &&
          f.body.includes("not linked to a staff profile")
        ),
    );
    fs.writeFileSync(
      out + "/live-results.json",
      JSON.stringify(
        { results, failures, errors, requests: responses.length },
        null,
        2,
      ),
    );
    console.log(
      JSON.stringify({
        checks: results.length,
        expectedSetupResponses: failures.length - unexpected.length,
        unexpectedHttpFailures: unexpected.length,
        pageErrors: errors.length,
        failedCreates: results
          .filter((x) => x.failedCreate)
          .map((x) => ({
            module: x.failedCreate,
            error: x.error.slice(0, 130),
          })),
      }),
    );
    assert.equal(
      results.filter((x) => x.failedCreate).length,
      0,
      "All live create flows must succeed",
    );
    assert.deepEqual(errors, []);
    assert.deepEqual(unexpected, []);
  } finally {
    await browser.close();
    server.kill("SIGTERM");
  }
})().catch((e) => {
  console.error(e.message);
  process.exitCode = 1;
});
