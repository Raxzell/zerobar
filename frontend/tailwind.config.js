/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      fontFamily: {
        // System fonts only: no web-font download, in keeping with zero-data.
        mono: ["ui-monospace", "SFMono-Regular", "Menlo", "Consolas", "monospace"],
      },
      colors: {
        screen: "#1c1300",
        glow: "#ffb000",
      },
      boxShadow: {
        screen: "inset 0 0 24px rgba(0,0,0,0.85), 0 0 18px rgba(255,176,0,0.18)",
        key: "0 3px 0 #0a0a0a, 0 4px 6px rgba(0,0,0,0.6)",
        keyDown: "0 1px 0 #0a0a0a",
      },
    },
  },
  plugins: [],
};
