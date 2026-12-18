// Display-only currency helpers. Every value coming from the API is in USDT;
// the dashboard can render it in INR using a reference USD/INR rate.

export const CURRENCY_STORAGE_KEY = "csai.display_currency";
export const FALLBACK_USD_INR_RATE = 88.0;

export function normalizeCurrency(value) {
  return String(value || "INR").toUpperCase() === "USDT" ? "USDT" : "INR";
}

export function currencyMeta(currency) {
  return currency === "INR"
    ? { code: "INR", symbol: "₹", locale: "en-IN" }
    : { code: "USDT", symbol: "", locale: "en-US" };
}

export function toDisplay(value, currency, rate) {
  const amount = Number(value ?? 0);
  return currency === "INR" ? amount * Number(rate || FALLBACK_USD_INR_RATE) : amount;
}

const digitsFor = (amount, currency) => {
  const abs = Math.abs(amount);
  if (abs === 0) return currency === "INR" ? 2 : 4;
  if (abs < 1) return currency === "INR" ? 4 : 6;
  return currency === "INR" ? 2 : 4;
};

export function formatPrice(value, currency = "INR", rate = FALLBACK_USD_INR_RATE) {
  const meta = currencyMeta(currency);
  const amount = toDisplay(value, currency, rate);
  const text = amount.toLocaleString(meta.locale, {
    minimumFractionDigits: digitsFor(amount, currency),
    maximumFractionDigits: digitsFor(amount, currency),
  });
  return `${meta.symbol}${text}`;
}

export function formatMoney(value, currency = "INR", rate = FALLBACK_USD_INR_RATE) {
  const meta = currencyMeta(currency);
  const amount = toDisplay(value, currency, rate);
  const text = amount.toLocaleString(meta.locale, {
    minimumFractionDigits: 0,
    maximumFractionDigits: 0,
  });
  return currency === "INR" ? `₹${text}` : `${text} USDT`;
}

export function formatRate(rate, currency = "INR") {
  if (currency !== "INR") return "1 USDT";
  return `₹${Number(rate || FALLBACK_USD_INR_RATE).toLocaleString("en-IN", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
}
