import { forwardRef, type ButtonHTMLAttributes } from 'react'

const paths = {
  plus: <path d="M12 5v14M5 12h14" />,
  refresh: (
    <>
      <path d="M20 12a8 8 0 1 1-2.6-5.9" />
      <path d="M20 4v5h-5" />
    </>
  ),
  close: <path d="M6 6l12 12M18 6L6 18" />,
  check: <path d="M5 12.5l4.5 4.5L19 7.5" />,
}

export type IconName = keyof typeof paths

type Props = Omit<ButtonHTMLAttributes<HTMLButtonElement>, 'children' | 'aria-label'> & {
  icon: IconName
  /** Accessible name and tooltip: an icon-only button has no visible text. */
  label: string
}

/** Light icon-only button; the visible glyph is decorative, `label` is what assistive technology reads. */
export const IconButton = forwardRef<HTMLButtonElement, Props>(function IconButton(
  { icon, label, className, type = 'button', ...rest },
  ref,
) {
  return (
    <button
      {...rest}
      ref={ref}
      type={type}
      className={`icon-btn icon-btn-${icon}${className ? ` ${className}` : ''}`}
      aria-label={label}
      title={label}
    >
      <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true" focusable="false">
        {paths[icon]}
      </svg>
    </button>
  )
})
