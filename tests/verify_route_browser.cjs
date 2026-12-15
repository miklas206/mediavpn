// Isolated profiles and app assignments. No service is contacted.
const { chromium, webkit } = require(
  process.env.PLAYWRIGHT_MODULE || "@playwright/test",
);
const assert = require("node:assert/strict");
const origin = process.env.MEDIAVPN_UI_URL || "http://127.0.0.1:24922";
const save = process.env.MEDIAVPN_SHOTS;
async function check(engine, width) {
  const browser = await (engine === "chromium" ? chromium : webkit).launch(
    engine === "chromium"
      ? {
          executablePath: process.env.MEDIAVPN_UI_BROWSER,
          args: ["--no-sandbox"],
        }
      : {},
  );
  try {
    const page = await browser.newPage({
      viewport: { width, height: 915 },
      reducedMotion: "reduce",
    });
    page.setDefaultTimeout(7500);
    const errors = [],
      writes = [];
    let failed = false,
      interrupted = true;
    const id = "a".repeat(24),
      pkg = "org.mediahub.mediaseed";
    const profiles = [
      {
        name: "Skagen",
        id,
        state: "connected",
        country: "Denmark",
        healthy: true,
        endpoint: "192.0.2.1",
        port: 51820,
        port_forwarding: true,
        forwardedPort: 41000,
        publicIp: "192.0.2.3",
      },
      {
        name: "København",
        id: "b".repeat(24),
        state: "stopped",
        endpoint: "192.0.2.2",
        port: 51820,
      },
    ];
    const seedbox = { enabled: true, profileId:id, publicIp:profiles[0].publicIp, ready:false };
    const assignments = {
      apps: [
        {
          id: "mediaseed",
          profileId: id,
          enabled: true,
          name: "MediaSeed",
          ready: true,
        },
      ],
      gateway: { enabled: true, profileId: id, profiles, ready: true },
    };
    const gateway = {
      enabled: true,
      configured: true,
      profileId: id,
      accountId: "c".repeat(32),
      apps: [
        { packageId: pkg, name: "MediaSeed" },
        { packageId: "org.mediahub.plex", name: "Plex" },
      ],
      checks: [],
      issues: [],
      zones: [{ id: "zone", name: "example.org" }],
      gateway: { ready: true, providerReady: true, prerequisites: [] },
      routes: [
        {
          id: "existing",
          hostname: "plex.example.org",
          label: "plex",
          packageId: "org.mediahub.plex",
          zoneId: "zone",
          localReady: false,
          dnsReady: true,
          httpsVerified: false,
          lastSuccessAt: 1797300000,
        },
      ],
      legacyConnections: [
        {
          name: "Tidligere",
          connected: true,
          hostnames: ["gammel.example.org"],
        },
      ],
    };
    page.on("pageerror", (err) => errors.push(err.message));
    page.on("dialog", (dialog) => dialog.dismiss());
    let saved;
    await page.route("**/*", async (route) => {
      const req = route.request(),
        url = new URL(req.url());
      if (url.origin !== origin) return route.abort();
      if (!url.pathname.startsWith("/api/")) return route.continue();
      const key = url.pathname.slice(5);
      if (req.method() !== "GET") writes.push(key);
      if (key === "profiles" && failed)
        return route.fulfill({ status: 503, json: { detail: "synthetic" } });
      if (key === "hub-web-gateway/config") {
        if (interrupted) {
          interrupted = false;
          return route.fulfill({
            status: 503,
            json: { detail: "Afbrudt. Prøv igen." },
          });
        }
        saved = req.postDataJSON();
        return route.fulfill({ json: { ...gateway, ...saved } });
      }
      let json =
        {
          "auth/status": { managed: true, needsSetup: false },
          "auth/me": {
            csrf: "synthetic",
            role: "administrator",
            username: "test",
            language: "da",
          },
          runtime: { enabled: true, seedbox },
          profiles,
          "hub-apps": assignments,
          "hub-web-gateway": gateway,
        }[key] || {};
      if (key.endsWith("/check-route"))
        json = {
          mediaSeed: "tun0",
          checkedAt: 1797300120,
          handshakeAt: 1797300000,
        };
      await route.fulfill({ json });
    });
    const snap = async (name) => {
      assert.equal(
        await page.evaluate(
          () => document.documentElement.scrollWidth > innerWidth + 2,
        ),
        false,
        "overflow at " + name,
      );
      if (save)
        await page.screenshot({
          path: save + "/" + name + "-" + engine + "-" + width + ".png",
        });
    };
    const card = page.locator("#profiles .profile").first();
    await page.goto(origin + "/static/index.html");
    await card.waitFor();
    assert.match(await card.textContent(), /192\.0\.2\.3/);
    await card.getByRole("button", { name: /Kontrollér rute/ }).press("Enter");
    await card.getByText(/rute gennem tun0/).waitFor();
    assert.match(
      await card.locator(".route-receipt strong").textContent(),
      /2026/,
    );
    await snap("rute");
    await card
      .getByRole("button", { name: "Stop", exact: true })
      .press("Enter");
    assert.equal(writes.length, 1);
    await card
      .getByRole("button", { name: /Domæne til MediaSeed/ })
      .press("Enter");
    const panel = page.locator("#web-gateway");
    await panel.locator(".gateway-route").last().waitFor();
    assert.equal(await panel.locator(".gateway-route").count(), 2);
    assert.equal(
      await panel
        .locator(".gateway-route")
        .last()
        .locator("select")
        .first()
        .inputValue(),
      pkg,
    );
    const local = panel.locator(".route-checks").first();
    assert.match(await local.textContent(), /DNS-post · Bekræftet/);
    assert.match(await local.textContent(), /Lokal app · Kræver kontrol/);
    assert.match(await local.textContent(), /Seneste vellykkede/);
    assert.match(await panel.textContent(), /gammel.example.org/);
    await panel.locator(".gateway-route").last().locator("input").fill("seed");
    await panel.locator("#gateway-activate").press("Enter");
    await page.getByText("Afbrudt. Prøv igen.", { exact: true }).waitFor();
    assert.equal(
      await panel
        .locator(".gateway-route")
        .last()
        .locator("input")
        .inputValue(),
      "seed",
    );
    await snap("domaene");
    await panel.locator("#gateway-activate").press("Enter");
    await page.waitForFunction(
      () => !document.querySelector("#gateway-activate"),
    );
    assert.equal(saved.routes[0].id, "existing");
    assert.equal(saved.routes[1].label, "seed");
    await page
      .locator(".route-checks")
      .first()
      .evaluate((e) => e.scrollIntoView({ block: "center" }));
    await snap("kontrol");
    const technical = panel.locator('[data-disclosure="technical"] > summary');
    const apps = panel.locator('[data-disclosure="apps"] > summary');
    await technical.focus();
    const style = await technical.evaluate((node) => {
      const css = getComputedStyle(node);
      return {
        visible: node.matches(":focus-visible") && parseFloat(css.outlineWidth) > 0,
        extent: Math.max(0, parseFloat(css.outlineWidth) + parseFloat(css.outlineOffset)),
      };
    });
    const first = await technical.boundingBox();
    const next = await apps.boundingBox();
    assert.ok(style.visible, "Keyboard focus must remain visible");
    assert.ok(
      next.y - first.y - first.height - style.extent >= 3,
      "The focus ring needs room between gateway disclosures at " + width,
    );
    await page.locator("#tab-cloudflare").press("ArrowLeft");
    assert.equal(await card.getAttribute("data-selected"), "true");
    failed = true;
    await page.evaluate(() => refreshStatus());
    await page.getByText(/viser det seneste svar/).waitFor();
    assert.equal(await page.locator(".status.connected").count(), 0);
    await snap("brud");
    failed = false;
    await page.evaluate(() => refreshStatus());
    await page.locator(".status.connected").first().waitFor();
    profiles[0].forwardedPort=null;
    profiles[0].portPending=true;
    await page.evaluate(() => refreshStatus());
    await card.getByText(/afventer en bekræftet port/).waitFor();
    await card.evaluate((e) => e.scrollIntoView({block:"start"}));
    await snap("port-afventer");
    Object.assign(seedbox,{ready:true,dedicatedPort:true,forwardedPort:55001});
    await page.evaluate(() => refreshStatus());
    await card.getByText(/separat Proton-port 55001/).waitFor();
    await snap("port-genoprettet");
    seedbox.publicIp = "192.0.2.4";
    profiles[0].publicIp = "192.0.2.5";
    await page.evaluate(() => refreshStatus());
    assert.doesNotMatch(await card.textContent(),/55001/);
    assert.deepEqual(errors, []);
    console.log(
      engine,
      width,
      "PASS route, keyboard, domain retry, protected records, reduced motion, reconnect",
    );
  } finally {
    await browser.close();
  }
}
(async () => {
  for (const name of ["chromium", "webkit"])
    for (const width of [390, 1440, 1920]) await check(name, width);
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
