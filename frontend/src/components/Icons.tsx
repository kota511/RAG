import type { ReactNode } from "react";

// Small line icons (24px grid, drawn with the text colour).
type Props = { size?: number };

function Icon({ size = 18, children, width = 2 }: Props & { children: ReactNode; width?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={width}
      strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      {children}
    </svg>
  );
}

export const BookIcon = (p: Props) => <Icon {...p}><path d="M4 19.5V5a2 2 0 0 1 2-2h14v16H6.5a2.5 2.5 0 0 0 0 5H20" /></Icon>;
export const TrashIcon = (p: Props) => <Icon {...p}><path d="M3 6h18M8 6V4h8v2M6 6l1 14h10l1-14" /></Icon>;
export const SendIcon = (p: Props) => <Icon {...p} width={2.2}><path d="M12 19V5M5 12l7-7 7 7" /></Icon>;
export const CloseIcon = (p: Props) => <Icon {...p}><path d="M6 6l12 12M18 6L6 18" /></Icon>;
export const MoonIcon = (p: Props) => <Icon {...p}><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z" /></Icon>;
export const SunIcon = (p: Props) => (
  <Icon {...p}><circle cx="12" cy="12" r="4" /><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" /></Icon>
);
export const NewTabIcon = (p: Props) => <Icon {...p}><path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5" /></Icon>;
export const FileIcon = (p: Props) => <Icon {...p}><path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9zM14 3v6h6" /></Icon>;
export const ChatIcon = (p: Props) => <Icon {...p}><path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z" /></Icon>;
export const CheckIcon = (p: Props) => <Icon {...p}><path d="M9 11l3 3 8-8M20 12v7a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h9" /></Icon>;

export function GoogleIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true">
      <circle cx="12" cy="12" r="11" fill="#fff" />
      <path fill="#3346ff" d="M17.6 12.2c0-.4 0-.8-.1-1.2H12v2.3h3.1a2.7 2.7 0 0 1-1.1 1.7v1.5h1.9c1.1-1 1.7-2.5 1.7-4.3z" />
      <path fill="#3346ff" d="M12 18c1.6 0 2.9-.5 3.9-1.4L14 15c-.5.4-1.2.6-2 .6a3.5 3.5 0 0 1-3.3-2.4H6.8v1.6A6 6 0 0 0 12 18z" />
      <path fill="#3346ff" d="M8.7 13.2a3.6 3.6 0 0 1 0-2.4V9.2H6.8a6 6 0 0 0 0 5.6z" />
      <path fill="#3346ff" d="M12 8.4c.9 0 1.7.3 2.3.9l1.7-1.7A6 6 0 0 0 6.8 9.2l1.9 1.6A3.5 3.5 0 0 1 12 8.4z" />
    </svg>
  );
}
