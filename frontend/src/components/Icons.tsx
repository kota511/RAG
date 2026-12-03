// Line icons on a 24px grid, drawn with the text colour (shapes after Lucide, ISC licence).
type Props = { size?: number; className?: string };

function icon(paths: string[], extra?: React.ReactNode) {
  return function Icon({ size = 16, className = "" }: Props) {
    return (
      <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2}
        strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" className={`flex-none ${className}`}>
        {paths.map((d) => <path key={d} d={d} />)}
        {extra}
      </svg>
    );
  };
}

export const PlusIcon = icon(["M5 12h14", "M12 5v14"]);
export const MinusIcon = icon(["M5 12h14"]);
export const SearchIcon = icon(["m21 21-4.3-4.3"], <circle cx="11" cy="11" r="8" />);
export const TrashIcon = icon(["M3 6h18", "M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6", "M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2", "M10 11v6", "M14 11v6"]);
export const FileTextIcon = icon(["M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7z", "M14 2v4a2 2 0 0 0 2 2h4", "M16 13H8", "M16 17H8", "M10 9H8"]);
export const TextIcon = icon(["M15 12H3", "M17 18H3", "M21 6H3"]);
export const VideoIcon = icon(["M2.5 17a24 24 0 0 1 0-10 2 2 0 0 1 1.4-1.4 50 50 0 0 1 16.2 0A2 2 0 0 1 21.5 7a24 24 0 0 1 0 10 2 2 0 0 1-1.4 1.4 50 50 0 0 1-16.2 0A2 2 0 0 1 2.5 17", "m10 15 5-3-5-3z"]);
export const GlobeIcon = icon(["M12 2a14.5 14.5 0 0 0 0 20 14.5 14.5 0 0 0 0-20", "M2 12h20"], <circle cx="12" cy="12" r="10" />);
export const SparklesIcon = icon(["M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9z", "M19 3v4", "M21 5h-4"]);
export const EraserIcon = icon(["m7 21-4.3-4.3a2.4 2.4 0 0 1 0-3.4l9.6-9.6a2.4 2.4 0 0 1 3.4 0l5.6 5.6a2.4 2.4 0 0 1 0 3.4L13 21", "M22 21H7", "m5 11 9 9"]);
export const ArrowUpIcon = icon(["m5 12 7-7 7 7", "M12 19V5"]);
export const ArrowUpRightIcon = icon(["M7 7h10v10", "M7 17 17 7"]);
export const ArrowRightIcon = icon(["M5 12h14", "m12 5 7 7-7 7"]);
export const ChevronLeftIcon = icon(["m15 18-6-6 6-6"]);
export const ChevronRightIcon = icon(["m9 18 6-6-6-6"]);
export const CloseIcon = icon(["M18 6 6 18", "m6 6 12 12"]);
export const CheckIcon = icon(["M20 6 9 17l-5-5"]);
export const DotIcon = icon([], <><circle cx="12" cy="12" r="10" /><circle cx="12" cy="12" r="1" /></>);
export const PlayIcon = icon(["M6 3l14 9-14 9z"]);
export const RetryIcon = icon(["M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8", "M3 3v5h5"]);
export const RefreshIcon = icon(["M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8", "M21 3v5h-5", "M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16", "M8 16H3v5"]);
export const LogOutIcon = icon(["M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4", "m16 17 5-5-5-5", "M21 12H9"]);
export const QuizIcon = icon(["m3 17 2 2 4-4", "m3 7 2 2 4-4", "M13 6h8", "M13 12h8", "M13 18h8"]);
export const ChatIcon = icon(["M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z"]);
export const ChartIcon = icon(["M3 3v18h18", "M18 17V9", "M13 17V5", "M8 17v-3"]);
export const UploadIcon = icon(["M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4", "m17 8-5-5-5 5", "M12 3v12"]);

/** 習 (to learn) = 羽, two wings with their ticks, over a base line: a young bird practising flight. */
export function Logo({ size = 20 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="#00D1FF" strokeWidth={2}
      strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M3 4h7v8.5c0 1.4-.8 2.2-2.2 2.2" /><path d="M5 7.5l2 1.3" /><path d="M5 10.8l2 1.3" />
      <path d="M14 4h7v8.5c0 1.4-.8 2.2-2.2 2.2" /><path d="M16 7.5l2 1.3" /><path d="M16 10.8l2 1.3" />
      <path d="M4 19.5h16" stroke="#33DAFF" />
    </svg>
  );
}

export function LogoTile({ small = false }: { small?: boolean }) {
  return (
    <span className={`flex flex-none items-center justify-center rounded-lg border border-ink-600 bg-ink-800 ${small ? "h-8 w-8 rounded-md" : "h-9 w-9"}`}>
      <Logo />
    </span>
  );
}

export function GoogleIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 48 48" aria-hidden="true">
      <path fill="#FFC107" d="M43.6 20.5H42V20H24v8h11.3C33.7 32.7 29.2 36 24 36c-6.6 0-12-5.4-12-12s5.4-12 12-12c3.1 0 5.8 1.2 7.9 3.1l5.7-5.7C34 6.1 29.3 4 24 4 12.9 4 4 12.9 4 24s8.9 20 20 20 20-8.9 20-20c0-1.3-.1-2.4-.4-3.5z" />
      <path fill="#FF3D00" d="M6.3 14.7l6.6 4.8C14.7 15.1 19 12 24 12c3.1 0 5.8 1.2 7.9 3.1l5.7-5.7C34 6.1 29.3 4 24 4 16.3 4 9.7 8.3 6.3 14.7z" />
      <path fill="#4CAF50" d="M24 44c5.2 0 9.9-2 13.4-5.2l-6.2-5.2c-2 1.5-4.5 2.4-7.2 2.4-5.2 0-9.6-3.3-11.3-8l-6.5 5C9.5 39.6 16.2 44 24 44z" />
      <path fill="#1976D2" d="M43.6 20.5H42V20H24v8h11.3c-.8 2.2-2.2 4.2-4.1 5.6l6.2 5.2C37 39.2 44 34 44 24c0-1.3-.1-2.4-.4-3.5z" />
    </svg>
  );
}
