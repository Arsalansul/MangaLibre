const GA_MEASUREMENT_ID_PATTERN = /^G-[A-Z0-9]+$/i;

export function isLocalHostname(hostname) {
  const normalized = hostname.trim().toLowerCase();

  return (
    normalized === "localhost" ||
    normalized === "127.0.0.1" ||
    normalized === "::1" ||
    normalized.endsWith(".localhost")
  );
}

export function isValidGaMeasurementId(measurementId) {
  return GA_MEASUREMENT_ID_PATTERN.test(measurementId.trim());
}

export function canUseAnalytics({ enabled, measurementId, hostname, nodeEnv }) {
  return (
    enabled === "true" &&
    nodeEnv === "production" &&
    isValidGaMeasurementId(measurementId ?? "") &&
    !isLocalHostname(hostname)
  );
}

export function trackPageView({ analyticsEnabled, gtag, pathname, search }) {
  if (!analyticsEnabled || !gtag) return false;

  const pagePath = search ? `${pathname}?${search}` : pathname;
  gtag("config", pagePath);
  return true;
}
