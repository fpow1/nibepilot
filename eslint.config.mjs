// Linting for the vanilla-JS frontend (no build step, scripts share window.NibePilot).
const browser = Object.fromEntries(
  [
    "window", "document", "localStorage", "sessionStorage", "fetch", "console", "setTimeout", "clearTimeout",
    "setInterval", "clearInterval", "requestAnimationFrame", "cancelAnimationFrame", "Intl", "matchMedia",
    "navigator", "location", "URL", "URLSearchParams", "Blob", "getComputedStyle", "ResizeObserver",
    "AbortController", "HTMLElement", "Event", "CustomEvent", "performance", "devicePixelRatio",
    "innerWidth", "innerHeight", "history", "FormData", "Node", "MutationObserver", "IntersectionObserver",
    "queueMicrotask", "structuredClone", "alert", "confirm", "Image", "FileReader", "atob", "btoa",
  ].map((n) => [n, "readonly"]),
);

export default [
  {
    files: ["nibepilot/frontend/**/*.js"],
    languageOptions: {
      ecmaVersion: 2022,
      sourceType: "script",
      globals: { ...browser, NIBEPILOT_I18N: "writable", NIBEPILOT_HELP: "writable" },
    },
    rules: {
      "no-undef": "error",
      "no-unused-vars": ["error", { args: "none", caughtErrors: "none", varsIgnorePattern: "^_" }],
      "no-dupe-keys": "error",
      "no-redeclare": "error",
      "no-unreachable": "error",
      "no-const-assign": "error",
      "no-dupe-else-if": "error",
      "no-self-assign": "error",
      "eqeqeq": ["error", "smart"],
    },
  },
];
