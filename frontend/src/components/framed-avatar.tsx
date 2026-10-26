import styles from "./framed-avatar.module.css";

export function FramedAvatar({ src, fallback, frame, className = "" }: { src?: string | null; fallback: string; frame?: string | null; className?: string }) {
  return <div className={`${styles.root} ${className}`} data-frame={frame || "none"}>
    {src ? <img src={src} alt="" /> : <div className={styles.fallback} aria-hidden="true">{fallback}</div>}
    {frame && <svg className={styles.ornament} viewBox="0 0 100 100" aria-hidden="true">
      {frame === "binding" ? <><path d="M3 24V3h21M76 3h21v21M97 76v21H76M24 97H3V76"/><path d="M9 17V9h8M83 9h8v8M91 83v8h-8M17 91H9v-8"/></> : <><path d="M4 28V4h24M72 4h24v24M96 72v24H72M28 96H4V72"/><path d="M4 18 18 4M82 4l14 14M96 82 82 96M18 96 4 82"/><path className={styles.accent} d="M44 4h12M96 44v12M56 96H44M4 56V44"/></>}
    </svg>}
  </div>;
}
