// Durum renkleri: DEFAULT yazı, strong dolgu tonu (değerler index.css ve themes.css içinde)
const tone = (name) => ({ DEFAULT: `rgb(var(--${name}) / <alpha-value>)`, strong: `rgb(var(--${name}-strong) / <alpha-value>)` });

/** @type {import('tailwindcss').Config} */
export default {
  darkMode: 'class',
  content: ["./index.html", "./src/**/*.{js,ts,jsx,tsx}"],
  theme: {
    extend: {
      colors: { border: "hsl(var(--border))", input: "hsl(var(--input))", ring: "hsl(var(--ring))", background: "hsl(var(--background))", foreground: "hsl(var(--foreground))", primary: { DEFAULT: "hsl(var(--primary))", foreground: "hsl(var(--primary-foreground))" }, secondary: { DEFAULT: "hsl(var(--secondary))", foreground: "hsl(var(--secondary-foreground))" }, destructive: { DEFAULT: "hsl(var(--destructive))", foreground: "hsl(var(--destructive-foreground))" }, muted: { DEFAULT: "hsl(var(--muted))", foreground: "hsl(var(--muted-foreground))" }, accent: { DEFAULT: "hsl(var(--accent))", foreground: "hsl(var(--accent-foreground))" }, card: { DEFAULT: "hsl(var(--card))", foreground: "hsl(var(--card-foreground))" },
        success: tone('success'), warning: tone('warning'), danger: tone('danger'), info: tone('info'), alt: tone('alt'),
        live: 'rgb(var(--live) / <alpha-value>)', caution: 'rgb(var(--caution) / <alpha-value>)',
        log: { DEFAULT: 'rgb(var(--log))', foreground: 'rgb(var(--log-foreground))', muted: 'rgb(var(--log-muted))', inset: 'var(--log-inset)' },
        field: { DEFAULT: 'rgb(var(--field))', foreground: 'rgb(var(--field-foreground))', placeholder: 'rgb(var(--field-placeholder))' } },
      borderRadius: { lg: "var(--radius)", md: "calc(var(--radius) - 2px)", sm: "calc(var(--radius) - 4px)", DEFAULT: "var(--radius-base)", xl: "var(--radius-xl)", "2xl": "var(--radius-2xl)", pill: "var(--radius-pill)" },
    },
  },
  plugins: [],
};
