import type { ReactNode } from 'react'
import type { MessageKey } from '@/core/i18n/i18nContext'
import { COMPANIES_PATH, DEALS_PATH, HOME_PATH, SETTINGS_PATH } from '@/core/router/paths'

/** Single source of truth for the authenticated menu (sidebar on desktop, floating bar on mobile). */
export type NavRoute = { to: string; labelKey: MessageKey; icon: ReactNode }

const icon = (children: ReactNode) => (
  <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
    {children}
  </svg>
)

export const navRoutes: NavRoute[] = [
  {
    to: HOME_PATH,
    labelKey: 'nav_trading',
    icon: icon(
      <>
        <path d="M4 7h16M4 12h16M4 17h10" />
      </>,
    ),
  },
  {
    to: DEALS_PATH,
    labelKey: 'nav_deals',
    icon: icon(
      <>
        <path d="M4 7h16v12H4zM8 7V5h8v2M4 12h16" />
      </>,
    ),
  },
  {
    to: COMPANIES_PATH,
    labelKey: 'nav_companies',
    icon: icon(
      <>
        <circle cx="11" cy="11" r="6" />
        <path d="m20 20-4.2-4.2M11 8v6M8 11h6" />
      </>,
    ),
  },
  {
    to: SETTINGS_PATH,
    labelKey: 'settings',
    icon: icon(
      <>
        <circle cx="12" cy="12" r="3" />
        <path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1Z" />
      </>,
    ),
  },
]

export const logoutIcon = icon(
  <>
    <path d="M10 4H7a3 3 0 0 0-3 3v10a3 3 0 0 0 3 3h3" />
    <path d="M14 8l4 4-4 4M18 12H9" />
  </>,
)
