/** Inline strokes rather than an icon package: we need nine glyphs, and the
 *  console's own set is not ours to ship. */
const s = { fill: 'none', stroke: 'currentColor', strokeWidth: 1.6,
            strokeLinecap: 'round' as const, strokeLinejoin: 'round' as const }

const Svg = ({ children }: { children: React.ReactNode }) =>
  <svg viewBox="0 0 16 16" aria-hidden="true">{children}</svg>

export const IAgents = () => <Svg><g {...s}>
  <circle cx="8" cy="5" r="2.4" /><path d="M3 13.2a5 5 0 0 1 10 0" /></g></Svg>
export const ISessions = () => <Svg><g {...s}>
  <rect x="2" y="3" width="12" height="10" rx="2" /><path d="M5 6.6h6M5 9.4h4" /></g></Svg>
export const ISearch = () => <Svg><g {...s}>
  <circle cx="7" cy="7" r="4.2" /><path d="m10.2 10.2 3 3" /></g></Svg>
export const ICopy = () => <Svg><g {...s}>
  <rect x="5.5" y="5.5" width="8" height="8" rx="1.6" />
  <path d="M10.5 3.5a1.6 1.6 0 0 0-1.6-1h-5a1.6 1.6 0 0 0-1.6 1.6v5a1.6 1.6 0 0 0 1 1.6" />
</g></Svg>
export const ICheck = () => <Svg><path {...s} d="m3 8.4 3.2 3.1L13 4.8" /></Svg>
export const IChevron = () => <Svg><path {...s} d="m4 6.2 4 3.6 4-3.6" /></Svg>
export const IPlus = () => <Svg><path {...s} d="M8 3.4v9.2M3.4 8h9.2" /></Svg>
export const IPanel = () => <Svg><g {...s}>
  <rect x="2" y="3" width="12" height="10" rx="2" /><path d="M10 3v10" /></g></Svg>
export const IDots = () => <Svg><g fill="currentColor" stroke="none">
  <circle cx="3.6" cy="8" r="1.25" /><circle cx="8" cy="8" r="1.25" />
  <circle cx="12.4" cy="8" r="1.25" /></g></Svg>
export const IClock = () => <Svg><g {...s}>
  <circle cx="8" cy="8" r="5.8" /><path d="M8 4.8V8l2.2 1.6" /></g></Svg>
export const ITokens = () => <Svg><g {...s}>
  <rect x="2.4" y="3.4" width="11.2" height="9.2" rx="1.8" /><path d="M2.4 6.6h11.2" /></g></Svg>
export const ITimer = () => <Svg><g {...s}>
  <circle cx="8" cy="9.2" r="4.6" /><path d="M8 6.8v2.4M6.4 2.6h3.2" /></g></Svg>
export const IBox = () => <Svg><g {...s}>
  <path d="M8 2.2 13.4 5v6L8 13.8 2.6 11V5z" /><path d="M2.6 5 8 7.8 13.4 5M8 7.8v6" />
</g></Svg>
export const IDocs = () => <Svg><g {...s}>
  <path d="M3 3.2c0-.7.5-1.2 1.2-1.2H12v10.5H4.2c-.7 0-1.2.5-1.2 1.2z" />
  <path d="M3 13.7c0-.7.5-1.2 1.2-1.2H12v1.5H4.2" /><path d="M6 5.2h3.6" /></g></Svg>
export const ISignOut = () => <Svg><g {...s}>
  <path d="M6.5 2.5H4a1.5 1.5 0 0 0-1.5 1.5v8A1.5 1.5 0 0 0 4 13.5h2.5" />
  <path d="M10 5.2 12.8 8 10 10.8M12.6 8H6.4" /></g></Svg>
export const IPeople = () => <Svg><g {...s}>
  <circle cx="6" cy="5.4" r="2.1" /><path d="M2 13a4 4 0 0 1 8 0" />
  <path d="M10.6 3.6a2.1 2.1 0 0 1 0 3.6M12 9.4a4 4 0 0 1 2 3.6" /></g></Svg>
export const IMemory = () => <Svg><g {...s}>
  <rect x="3" y="2.4" width="10" height="11.2" rx="1.8" /><path d="M5.6 5.4h4.8M5.6 8h4.8M5.6 10.6h2.8" /></g></Svg>
export const IFolder = () => <Svg><g {...s}>
  <path d="M2.4 4.4c0-.6.5-1.1 1.1-1.1h2.6l1.4 1.5h5c.6 0 1.1.5 1.1 1.1v5.7c0 .6-.5 1.1-1.1 1.1H3.5c-.6 0-1.1-.5-1.1-1.1z" /></g></Svg>
export const IFile = () => <Svg><g {...s}>
  <path d="M4 2.4h5.2L12.4 5.6v8H4z" /><path d="M9 2.4v3.4h3.4" /></g></Svg>
