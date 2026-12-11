// Real platform -> registration -> delivered invitation -> independent owner login.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const crypto = require("node:crypto");
const delay = (ms) => new Promise((r) => setTimeout(r, ms));
function totp(secret) {
  const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567",
    bytes = [];
  let value = 0,
    bits = 0;
  for (const letter of secret.replace(/=+$/, "")) {
    value = (value << 5) | alphabet.indexOf(letter);
    bits += 5;
    if (bits >= 8) {
      bits -= 8;
      bytes.push((value >>> bits) & 255);
      value &= (1 << bits) - 1;
    }
  }
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30000)));
  const digest = crypto
      .createHmac("sha1", Buffer.from(bytes))
      .update(counter)
      .digest(),
    offset = digest.at(-1) & 15;
  return String((digest.readUInt32BE(offset) & 0x7fffffff) % 1000000).padStart(
    6,
    "0",
  );
}
module.exports = async function verifyLodgeOnboarding({
  browser,
  config: c,
  results,
}) {
  assert.ok(
    c.platform,
    "The disposable stack must provision an independent Super Admin with authenticator MFA",
  );
  const platform = await browser.newContext({
    viewport: { width: 1440, height: 1000 },
    locale: "en-ZA",
    timezoneId: "Africa/Johannesburg",
  });
  const page = await platform.newPage();
  page.setDefaultTimeout(15000);
  function mailbox() {
    return fs.existsSync(c.mailbox)
      ? JSON.parse(fs.readFileSync(c.mailbox))
      : [];
  }
  async function delivered(after, email, pattern) {
    for (let i = 0; i < 150; i++) {
      const match = mailbox()
        .slice(after)
        .filter((m) => m.to.toLowerCase() === email.toLowerCase())
        .map((m) => m.body.match(pattern)?.[1])
        .find(Boolean);
      if (match) return match;
      await delay(300);
    }
    throw Error(
      "The real mail worker did not deliver the expected lodge invitation or sign-in code",
    );
  }
  try {
    await page.goto(c.base + "/login");
    await page.getByLabel("Email", { exact: true }).fill(c.platform.email);
    await page
      .getByLabel("Password", { exact: true })
      .fill(c.platform.password);
    await page.getByRole("button", { name: "Sign in", exact: true }).click();
    await page
      .getByLabel("Authenticator code", { exact: true })
      .fill(totp(c.platform.totpSecret));
    await page.getByRole("button", { name: "Sign in", exact: true }).click();
    await page.waitForURL("**/super-admin");
    const run = Date.now();
    for (const [index, sku] of ["Basic", "Standard", "Premium"].entries()) {
      console.log(
        "Registering and signing into",
        sku,
        "lodge through the real browser/API",
      );
      const email = [
        `qa.owner+${run}@gmail.com`,
        `front.office+${run}@safari-lodge.co.za`,
        `o'connor.${run}@lodge-business.com`,
      ][index];
      const beforeInvitation = mailbox().length;
      await page.goto(c.base + "/super-admin/lodges");
      await page
        .getByRole("button", { name: "+ Register lodge", exact: true })
        .click();
      const dialog = page.getByRole("dialog");
      await dialog
        .getByLabel("Lodge name", { exact: true })
        .fill(`Disposable QA ${sku} ${run}`);
      await dialog
        .getByLabel("Time zone", { exact: true })
        .fill("Johannesburg");
      await page
        .getByRole("option", { name: "Africa/Johannesburg", exact: true })
        .click();
      await dialog
        .getByRole("button", { name: "Continue", exact: true })
        .click();
      const selected = dialog.getByLabel("Package", { exact: true });
      await selected.selectOption(sku);
      await selected.press("Enter");
      assert.equal(await selected.isVisible(), true);
      assert.equal(await selected.inputValue(), sku);
      await dialog
        .getByRole("button", { name: "Continue", exact: true })
        .click();
      await dialog
        .getByLabel("Full name", { exact: true })
        .fill("QA Lodge Owner");
      await dialog.getByLabel("Email address", { exact: true }).fill(email);
      assert.equal(
        await dialog
          .getByLabel("Email address", { exact: true })
          .evaluate((el) => el.checkValidity()),
        true,
      );
      const registered = page.waitForResponse(
        (r) =>
          r.request().method() === "POST" &&
          new URL(r.url()).pathname === "/api/v1/platform/lodges",
      );
      await dialog
        .getByRole("button", { name: "Register lodge", exact: true })
        .click();
      const response = await registered;
      assert.equal(
        response.status(),
        200,
        `Registration ${sku} must accept a valid email`,
      );
      const lodge = await response.json();
      assert.equal(response.request().postDataJSON().package, sku);
      await dialog.waitFor({ state: "hidden" });
      const records = await (
        await platform.request.get(c.base + "/api/v1/platform/lodges")
      ).json();
      assert.equal(
        records.find((l) => l.id === lodge.id).subscription.package,
        sku,
      );
      assert.equal(
        (
          await platform.request.get(
            c.base + `/api/v1/lodges/${lodge.id}/dashboard`,
          )
        ).status(),
        403,
        "Super Admin must remain platform-only",
      );
      const link = await delivered(
        beforeInvitation,
        email,
        /(https?:\/\/[^\s]+\/activate#token=[^\s]+)/,
      );
      assert.equal(new URL(link).origin, c.base);
      const owner = await browser.newContext({
          viewport: { width: index === 1 ? 375 : 1366, height: 1000 },
          locale: "en-ZA",
          timezoneId: "Africa/Johannesburg",
        }),
        ownerPage = await owner.newPage();
      ownerPage.setDefaultTimeout(15000);
      try {
        const password = crypto.randomBytes(24).toString("base64url");
        await ownerPage.goto(link);
        await ownerPage
          .getByLabel("New password", { exact: true })
          .fill(password);
        await ownerPage
          .getByLabel("Confirm password", { exact: true })
          .fill(password);
        await ownerPage
          .getByRole("button", { name: "Activate my account", exact: true })
          .click();
        await ownerPage.waitForURL("**/dashboard");
        const me = await (
          await owner.request.get(c.base + "/api/v1/auth/me")
        ).json();
        assert.equal(me.is_super_admin, false);
        assert.equal(me.email, email.toLowerCase());
        assert.equal(me.memberships.length, 1);
        assert.equal(me.memberships[0].lodge_id, lodge.id);
        assert.equal(me.memberships[0].package, sku);
        assert.equal(me.memberships[0].subscription_status, "Active");
        assert.equal(
          (
            await owner.request.get(c.base + "/api/v1/platform/lodges")
          ).status(),
          403,
        );
        assert.equal(
          (
            await owner.request.get(
              c.base + `/api/v1/lodges/${c.lodge}/dashboard`,
            )
          ).status(),
          403,
        );
        await ownerPage.evaluate(
          ({ u, l }) => localStorage.setItem(`safarios-tour:${u}:${l}`, "done"),
          { u: me.id, l: lodge.id },
        );
        await ownerPage.goto(c.base + "/dashboard");
        await ownerPage
          .locator('summary[aria-label="Account menu"]:visible')
          .first()
          .click();
        await ownerPage
          .getByRole("button", { name: "Sign out", exact: true })
          .click();
        await ownerPage.waitForURL("**/login");
        const beforeCode = mailbox().length;
        await ownerPage.getByLabel("Email", { exact: true }).fill(email);
        await ownerPage.getByLabel("Password", { exact: true }).fill(password);
        await ownerPage
          .getByRole("button", { name: "Sign in", exact: true })
          .click();
        await ownerPage
          .getByLabel("Email sign-in code", { exact: true })
          .waitFor();
        assert.equal(
          (await owner.request.get(c.base + "/api/v1/auth/me")).status(),
          401,
        );
        const code = await delivered(beforeCode, email, /code is (\d{6})/);
        await ownerPage
          .getByLabel("Email sign-in code", { exact: true })
          .fill(code);
        await ownerPage
          .getByRole("button", { name: "Verify and sign in", exact: true })
          .click();
        await ownerPage.waitForURL("**/dashboard");
        assert.equal(
          (
            await owner.request.get(
              c.base + `/api/v1/lodges/${lodge.id}/dashboard`,
            )
          ).status(),
          200,
        );
        results.push({
          lodge_onboarding: {
            package: sku,
            registration: 200,
            invitation_delivered: true,
            activation: true,
            password_email_login: true,
            cross_account_denied: true,
          },
        });
      } finally {
        await owner.close();
      }
    }
  } finally {
    await platform.close();
  }
};
