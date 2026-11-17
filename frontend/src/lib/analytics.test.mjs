import assert from "node:assert/strict";
import test from "node:test";

import { canUseAnalytics, isLocalHostname, trackPageView } from "./analytics.mjs";

const productionConfig = {
  enabled: "true",
  measurementId: "G-TEST123456",
  hostname: "mangalibre.com",
  nodeEnv: "production",
};

test("analytics requires a measurement ID", () => {
  assert.equal(canUseAnalytics({ ...productionConfig, measurementId: "" }), false);
});

test("analytics requires the explicit enable flag", () => {
  assert.equal(canUseAnalytics({ ...productionConfig, enabled: "false" }), false);
  assert.equal(canUseAnalytics({ ...productionConfig, enabled: undefined }), false);
});

test("local hostnames always disable analytics", () => {
  for (const hostname of ["localhost", "app.localhost", "127.0.0.1", "::1"]) {
    assert.equal(isLocalHostname(hostname), true);
    assert.equal(canUseAnalytics({ ...productionConfig, hostname }), false);
  }
});

test("a production hostname with explicit configuration enables analytics", () => {
  assert.equal(canUseAnalytics(productionConfig), true);
});

test("development mode disables analytics even with explicit configuration", () => {
  assert.equal(canUseAnalytics({ ...productionConfig, nodeEnv: "development" }), false);
});

test("invalid identifiers cannot produce an analytics script URL", () => {
  assert.equal(canUseAnalytics({ ...productionConfig, measurementId: "undefined" }), false);
});

test("disabled analytics does not send a pageview", () => {
  const calls = [];
  assert.equal(
    trackPageView({
      analyticsEnabled: false,
      gtag: (...args) => calls.push(args),
      pathname: "/catalog",
      search: "page=2",
    }),
    false,
  );
  assert.deepEqual(calls, []);
});

test("SPA navigation sends each enabled pageview", () => {
  const calls = [];
  const gtag = (...args) => calls.push(args);

  trackPageView({ analyticsEnabled: true, gtag, pathname: "/catalog", search: "" });
  trackPageView({
    analyticsEnabled: true,
    gtag,
    pathname: "/catalog",
    search: "page=2",
  });

  assert.deepEqual(calls, [
    ["config", "/catalog"],
    ["config", "/catalog?page=2"],
  ]);
});
