"use client";

import { useEffect, useRef, useState } from "react";
import type { CSSProperties } from "react";
import Image from "next/image";
import styles from "./framed-avatar.module.css";
import { avatarFrameRenderers } from "@/lib/avatar-frame-renderers";
import type { AvatarFrameAssetSize } from "./framed-avatar";

/** Only the large, visible preview can animate; no canvas or render loop. */
export function IllustratedAvatar({ src, fallback, className, compact, frame, assetSize }: {
  src?: string | null; fallback: string; className: string; compact: boolean; frame: string; assetSize: AvatarFrameAssetSize;
}) {
  const config = avatarFrameRenderers[frame];
  const root = useRef<HTMLDivElement>(null);
  const [visible, setVisible] = useState(false);
  useEffect(() => {
    if (!config || config.kind !== "raster" || compact || !root.current) return;
    let intersecting = false;
    const update = () => setVisible(intersecting && !document.hidden);
    const observer = new IntersectionObserver(([entry]) => {
      intersecting = entry.isIntersecting;
      update();
    });
    observer.observe(root.current);
    document.addEventListener("visibilitychange", update);
    return () => {
      observer.disconnect();
      document.removeEventListener("visibilitychange", update);
    };
  }, [compact, config]);

  if (!config || config.kind !== "raster") return null;

  const asset = config.assets[assetSize];
  return <div ref={root} className={`${styles.root} ${styles.illustrated} ${frame === "ember-dragon" ? styles.dragon : ""} ${className}`}
    style={{ "--portrait-inset": compact ? "9%" : config.portrait_inset, "--frame-mask": `url('/avatar-frames/${asset.file}')` } as CSSProperties}
    data-frame={frame} data-compact={compact || undefined} data-effects-visible={visible || undefined}>
    <div className={styles.illustratedPortrait}>
      {src ? <img src={src} alt="" /> : <div className={styles.fallback} aria-hidden="true">{fallback}</div>}
    </div>
    <Image className={styles.frameArt} src={`/avatar-frames/${asset.file}`} alt="" fill
      sizes={compact ? "48px" : "(max-width: 720px) 78px, 150px"} />
    {!compact && <div className={`${styles.frameEffects} ${frame === "ember-dragon" ? styles.dragonEffects : ""}`} aria-hidden="true">
      <span className={styles.dragonHeat} />
      <span className={styles.dragonEmbers} />
      <span className={styles.dragonCore} />
      <span className={styles.frameAura} />
      <span className={styles.frameSheen} />
    </div>}
  </div>;
}
