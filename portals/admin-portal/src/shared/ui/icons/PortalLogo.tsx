export function PortalLogoIcon({ className = '' }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" className={className} fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <path
        d="M12 3.75 18.95 7.8v8.4L12 20.25 5.05 16.2V7.8L12 3.75Z"
        stroke="currentColor"
        strokeWidth="1.7"
        strokeLinejoin="round"
      />
      <path
        d="M8.25 10.65 12 8.5l3.75 2.15v2.7L12 15.5l-3.75-2.15v-2.7Z"
        stroke="currentColor"
        strokeWidth="1.7"
        strokeLinejoin="round"
      />
      <path d="M12 8.5V5.35M8.25 10.65 5.55 9.1M15.75 10.65l2.7-1.55M8.25 13.35l-2.7 1.55M15.75 13.35l2.7 1.55M12 15.5v3.15" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" />
      <circle cx="12" cy="5.35" r="1.15" fill="currentColor" />
      <circle cx="5.55" cy="9.1" r="1.15" fill="currentColor" />
      <circle cx="18.45" cy="9.1" r="1.15" fill="currentColor" />
      <circle cx="5.55" cy="14.9" r="1.15" fill="currentColor" />
      <circle cx="18.45" cy="14.9" r="1.15" fill="currentColor" />
      <circle cx="12" cy="18.65" r="1.15" fill="currentColor" />
      <circle cx="12" cy="12" r="1.45" fill="currentColor" />
    </svg>
  )
}
