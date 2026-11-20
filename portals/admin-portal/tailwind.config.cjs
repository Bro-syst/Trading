// Theme tokens live in src/theme/tokens.css as plain colors. Tailwind 3 cannot apply an
// opacity modifier to `bg-[var(--x)]/20`, so tokens that need transparency are exposed as
// named colors built with color-mix(): `bg-primary/20`, `bg-surface/95`.
const tokenColor = (name) => `color-mix(in srgb, var(--${name}) calc(<alpha-value> * 100%), transparent)`

// Status palettes taken from the JetBrains PyCharm New UI palette (Int UI Light / Dark).
// Light-mode text shades (600-800) are darkened to keep WCAG AA contrast on tinted badges.
// Convention in components: light mode uses 200/300 borders and 700 text,
// dark mode uses 500 tinted borders/backgrounds and 300 text.
const success = {
  50: '#f2fcf3',
  200: '#c5e5cc',
  300: '#73bd79',
  400: '#5fad65',
  500: '#57965c',
  600: '#1a6a31',
  700: '#155a29',
  800: '#124d24',
}

const danger = {
  50: '#fff7f7',
  200: '#fad4d8',
  300: '#eb938d',
  400: '#e37774',
  500: '#db5c5c',
  600: '#b02a38',
  700: '#9d2431',
  800: '#8a1f2b',
}

const warning = {
  50: '#fffaeb',
  200: '#fceba4',
  300: '#e8c25f',
  400: '#e0a93e',
  500: '#d6ae58',
  600: '#8a5503',
  700: '#7d4f02',
  800: '#6b4302',
}

const neutral = {
  50: '#f7f8fa',
  200: '#dfe1e5',
  300: '#c9ccd6',
  400: '#a8adbd',
  500: '#868a91',
  600: '#6c707e',
  700: '#494b57',
  800: '#383a42',
  900: '#2b2d30',
  950: '#1e1f22',
}

const info = {
  200: '#99bbff',
  300: '#83acfc',
  500: '#3574f0',
  700: '#315fbd',
}

/** @type {import('tailwindcss').Config} */
module.exports = {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  darkMode: 'class',
  theme: {
    // Only the project palette is available; default Tailwind hues are intentionally removed.
    colors: {
      transparent: 'transparent',
      current: 'currentColor',
      white: '#ffffff',
      black: '#000000',
      primary: tokenColor('primary'),
      surface: tokenColor('surface'),
      'surface-muted': tokenColor('surface-muted'),
      success,
      danger,
      warning,
      neutral,
      info,
    },
    extend: {
      borderColor: {
        DEFAULT: 'var(--border)',
      },
    },
  },
  plugins: [],
}
