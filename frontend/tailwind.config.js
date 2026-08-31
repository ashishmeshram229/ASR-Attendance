/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        // Semantic names, so the recognition states read clearly in markup.
        ink: { DEFAULT: '#0b1220', soft: '#1a2436', muted: '#8a97ab' },
        ok: { bg: '#0f3a24', border: '#1f8a4c', text: '#5ff0a4' },
        warn: { bg: '#3d2f08', border: '#b8860b', text: '#ffd45e' },
        bad: { bg: '#3d1414', border: '#c23b3b', text: '#ff8a8a' },
      },
      fontFamily: {
        mono: ['ui-monospace', 'SFMono-Regular', 'Menlo', 'monospace'],
      },
    },
  },
  plugins: [],
}
