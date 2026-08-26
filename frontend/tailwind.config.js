/** @see https://tailwindcss.com/docs/configuration */
const defaultTheme = require("tailwindcss/defaultTheme");

/** @type {import('tailwindcss').Config} */
module.exports = {
  content: [
    "./src/pages/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/components/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/app/**/*.{js,ts,jsx,tsx,mdx}",
  ],
  theme: {
    extend: {
      colors: {
        background: "var(--background)",
        foreground: "var(--foreground)",
        primary: {
          DEFAULT: "#f97316",
          foreground: "#ffffff",
        },
        secondary: {
          DEFAULT: "#6366f1",
          foreground: "#ffffff",
        },
        card: {
          DEFAULT: "#1e1e2e",
          foreground: "#cdd6f4",
        },
        sidebar: {
          DEFAULT: "#181825",
          foreground: "#cdd6f4",
        },
        muted: {
          DEFAULT: "#45475a",
          foreground: "#a6adc8",
        },
        border: "#313244",
      },
      fontFamily: {
        sans: ["Inter", ...defaultTheme.fontFamily.sans],
      },
      borderRadius: {
        lg: "0.75rem",
        md: "0.5rem",
        sm: "0.25rem",
      },
    },
  },
  plugins: [require("tailwindcss-animate")],
};
