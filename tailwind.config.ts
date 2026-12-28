import type { Config } from "tailwindcss";

// Colour, type and motion are in client/src/index.css, and the look of every part in client/src/styles.
// Tailwind only evens out the browsers' own styles.
export default {
  content: ["./client/index.html", "./client/src/**/*.{ts,tsx}"],
} satisfies Config;
