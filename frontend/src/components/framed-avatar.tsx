import styles from "./framed-avatar.module.css";
import { IllustratedAvatar } from "./dragon-avatar";
import { isIllustratedFrame } from "@/lib/avatar-frame-renderers";

export type AvatarFrameAssetSize = "compact" | "medium" | "large";

export function FramedAvatar({ src, fallback, frame, className = "", compact = false, assetSize }: { src?: string | null; fallback: string; frame?: string | null; className?: string; compact?: boolean; assetSize?: AvatarFrameAssetSize }) {
  if (frame && isIllustratedFrame(frame)) return <IllustratedAvatar src={src} fallback={fallback} className={className} compact={compact} frame={frame} assetSize={assetSize ?? (compact ? "compact" : "large")} />;
  return <div className={`${styles.root} ${className}`} data-frame={frame || "none"} data-compact={compact || undefined}>
    {src ? <img src={src} alt="" /> : <div className={styles.fallback} aria-hidden="true">{fallback}</div>}
    {frame && <svg className={styles.ornament} viewBox="0 0 100 100" aria-hidden="true">
      {frame === "binding" && <>
        <path className={styles.bindingShadow} d="M2 29V2h27M71 2h27v27M98 71v27H71M29 98H2V71" />
        <path className={styles.bindingMetal} d="M3 27V3h24M73 3h24v24M97 73v24H73M27 97H3V73" />
        <path className={styles.bindingEngraving} d="M8 22V8h14M78 8h14v14M92 78v14H78M22 92H8V78" />
        <g className={styles.bindingRivets}><circle cx="8" cy="8" r="1.5"/><circle cx="92" cy="8" r="1.5"/><circle cx="92" cy="92" r="1.5"/><circle cx="8" cy="92" r="1.5"/></g>
      </>}
      {frame === "ex-libris" && <>
        <path className={styles.bookplateShadow} d="M3 31V3h28M69 3h28v28M97 69v28H69M31 97H3V69" />
        <path className={styles.bookplateMetal} d="M4 29V4h25M71 4h25v25M96 71v25H71M29 96H4V71" />
        <path className={styles.bookplateFlourish} d="M4 20 20 4M4 28Q12 25 15 17Q17 9 28 4M80 4l16 16M72 4q11 5 13 13 3 8 11 11M96 80 80 96M96 72q-8 3-11 11-2 8-13 13M20 96 4 80M28 96q-11-5-13-13-3-8-11-11" />
        <path className={styles.accent} d="M43 4h14M96 43v14M57 96H43M4 57V43" />
        <g className={styles.seals}><rect x="47" y="1.5" width="6" height="5"/><rect x="93.5" y="47" width="5" height="6"/><rect x="47" y="93.5" width="6" height="5"/><rect x="1.5" y="47" width="5" height="6"/></g>
      </>}
      {frame === "silver-imprint" && <>
        <rect className={styles.silverShadow} x="2.5" y="2.5" width="95" height="95" rx="1" />
        <rect className={styles.silverBase} x="4" y="4" width="92" height="92" rx="1" pathLength="100" />
        <rect className={styles.silverInner} x="7.5" y="7.5" width="85" height="85" rx="1" />
        <rect className={styles.silverShimmer} x="4" y="4" width="92" height="92" rx="1" pathLength="100" />
        <path className={styles.silverEtching} d="M4 27V4h23M73 4h23v23M96 73v23H73M27 96H4V73M9 20 20 9M80 9l11 11M91 80 80 91M20 91 9 80" />
        <g className={styles.silverStuds}><path d="m4 4 5 2-3 3Z"/><path d="m96 4-5 2 3 3Z"/><path d="m96 96-5-2 3-3Z"/><path d="m4 96 5-2-3-3Z"/></g>
      </>}
      {frame === "crimson-eclipse" && <>
        <path className={styles.eclipseShadow} d="M2 34V2h32M66 2h32v32M98 66v32H66M34 98H2V66" />
        <path className={styles.eclipseMetal} d="M4 31V4h27M69 4h27v27M96 69v27H69M31 96H4V69" />
        <path className={styles.eclipseArc} pathLength="100" d="M18 4H82M96 18V82M82 96H18M4 82V18" />
        <g className={styles.eclipseMarks}><path d="m50 1 4 4-4 4-4-4Z"/><path d="m99 50-4 4-4-4 4-4Z"/><path d="m50 99-4-4 4-4 4 4Z"/><path d="m1 50 4-4 4 4-4 4Z"/></g>
      </>}
      {frame === "golden-chapter" && <>
        <rect className={styles.goldShadow} x="2" y="2" width="96" height="96" />
        <rect className={styles.goldLeaf} x="4" y="4" width="92" height="92" pathLength="100" />
        <rect className={styles.goldInner} x="8" y="8" width="84" height="84" />
        <path className={styles.goldCorners} d="M4 25 25 4M4 17 17 4M75 4l21 21M83 4l13 13M96 75 75 96M96 83 83 96M25 96 4 75M17 96 4 83" />
        <rect className={styles.goldGleam} x="4" y="4" width="92" height="92" pathLength="100" />
      </>}
      {frame === "moonlit-archive" && <>
        <path className={styles.moonShadow} d="M3 30V3h27M70 3h27v27M97 70v27H70M30 97H3V70" />
        <path className={styles.moonSteel} d="M4 28V4h24M72 4h24v24M96 72v24H72M28 96H4V72" />
        <path className={styles.moonCrescents} d="M8 23Q23 8 38 8Q26 13 25 25Q13 26 8 38M92 23Q77 8 62 8Q74 13 75 25Q87 26 92 38M92 77Q77 92 62 92Q74 87 75 75Q87 74 92 62M8 77Q23 92 38 92Q26 87 25 75Q13 74 8 62" />
        <g className={styles.moonStars}><circle cx="50" cy="4" r="1.6"/><circle cx="96" cy="50" r="1.6"/><circle cx="50" cy="96" r="1.6"/><circle cx="4" cy="50" r="1.6"/></g>
      </>}
      {frame === "living-ink" && <>
        <rect className={styles.inkShadow} x="2.5" y="2.5" width="95" height="95" />
        <path className={styles.inkStroke} pathLength="100" d="M4 31Q7 20 4 4Q20 7 31 4M69 4Q80 7 96 4Q93 20 96 31M96 69Q93 80 96 96Q80 93 69 96M31 96Q20 93 4 96Q7 80 4 69" />
        <path className={styles.inkPulse} pathLength="100" d="M4 31Q7 20 4 4Q20 7 31 4M69 4Q80 7 96 4Q93 20 96 31M96 69Q93 80 96 96Q80 93 69 96M31 96Q20 93 4 96Q7 80 4 69" />
        <g className={styles.inkDrops}><circle cx="10" cy="10" r="2.2"/><circle cx="90" cy="10" r="1.5"/><circle cx="90" cy="90" r="2.2"/><circle cx="10" cy="90" r="1.5"/></g>
      </>}
      {frame === "field-herbarium" && <>
        <rect className={styles.herbariumBinding} x="4" y="4" width="92" height="92" />
        <g className={styles.herbariumSprigs}>
          <path d="M5 31Q12 17 28 6M8 24l9-1M13 17l2 8M19 12l8 1M95 69Q88 83 72 94M92 76l-9 1M87 83l-2-8M81 88l-8-1" />
          <path className={styles.herbariumLeaves} d="M10 25q-7-1-5-6 6 0 5 6m7-8q-1-7 5-6 1 5-5 6m66 66q7 1 5 6-6 0-5-6m-7 8q1 7-5 6-1-5 5-6" />
        </g>
        <g className={styles.herbariumFlowers}>
          <path d="M26 7c-5-7-10 1-3 4-7 3-2 11 3 4 5 7 10-1 3-4 7-3 2-11-3-4Z"/><circle cx="26" cy="11" r="1.8"/>
          <path d="M74 93c5 7 10-1 3-4 7-3 2-11-3-4-5-7-10 1-3 4-7 3-2 11 3 4Z"/><circle cx="74" cy="89" r="1.8"/>
          <circle cx="7" cy="34" r="2.2"/><circle cx="93" cy="66" r="2.2"/>
        </g>
      </>}
      {frame === "sakura-margins" && <>
        <path className={styles.sakuraBranch} d="M3 34Q13 22 31 18M6 28Q18 27 23 12M97 66Q87 78 69 82M94 72Q82 73 77 88" />
        <g className={styles.sakuraBlossoms}>
          <path d="M13 24c-5-6-9 1-3 4-6 3-1 9 3 4 4 6 9-1 3-4 6-3 1-9-3-4Z"/><path d="M25 17c-4-5-8 1-2 3-5 3-1 8 2 4 4 5 8-1 3-4 5-2 1-8-3-3Z"/>
          <path d="M87 76c5 6 9-1 3-4 6-3 1-9-3-4-4-6-9 1-3 4-6 3-1 9 3 4Z"/><path d="M75 83c4 5 8-1 2-3 5-3 1-8-2-4-4-5-8 1-3 4-5 2-1 8 3 3Z"/>
        </g>
        <g className={styles.sakuraPetals}><path d="M42 4q6 3 1 8-5-2-1-8Z"/><path d="M96 43q-3 6-8 1 2-5 8-1Z"/><path d="M58 96q-6-3-1-8 5 2 1 8Z"/><path d="M4 57q3-6 8-1-2 5-8 1Z"/></g>
      </>}
      {frame === "midnight-peony" && <>
        <rect className={styles.peonyShadow} x="3" y="3" width="94" height="94" />
        <path className={styles.peonyGold} d="M4 34V4h30M66 4h30v30M96 66v30H66M34 96H4V66" />
        <path className={styles.peonyVines} d="M5 34Q9 18 34 5M66 5Q91 18 95 34M95 66Q91 82 66 95M34 95Q9 82 5 66" />
        <g className={styles.peonyFlowers}>
          <g transform="translate(9 9)"><path d="M0 0c4-10 10-10 10 0 8-7 12-1 5 5 10 0 10 7 0 9 7 7 1 12-5 5 0 10-7 10-9 0-7 7-12 1-5-5-10 0-10-7 0-9-7-7-1-12 5-5Z"/><circle cx="5" cy="7" r="3"/></g>
          <g transform="translate(91 9) rotate(90)"><path d="M0 0c4-10 10-10 10 0 8-7 12-1 5 5 10 0 10 7 0 9 7 7 1 12-5 5 0 10-7 10-9 0-7 7-12 1-5-5-10 0-10-7 0-9-7-7-1-12 5-5Z"/><circle cx="5" cy="7" r="3"/></g>
          <g transform="translate(91 91) rotate(180)"><path d="M0 0c4-10 10-10 10 0 8-7 12-1 5 5 10 0 10 7 0 9 7 7 1 12-5 5 0 10-7 10-9 0-7 7-12 1-5-5-10 0-10-7 0-9-7-7-1-12 5-5Z"/><circle cx="5" cy="7" r="3"/></g>
          <g transform="translate(9 91) rotate(270)"><path d="M0 0c4-10 10-10 10 0 8-7 12-1 5 5 10 0 10 7 0 9 7 7 1 12-5 5 0 10-7 10-9 0-7 7-12 1-5-5-10 0-10-7 0-9-7-7-1-12 5-5Z"/><circle cx="5" cy="7" r="3"/></g>
        </g>
      </>}
    </svg>}
  </div>;
}
