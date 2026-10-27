import { avatarFrameRenderers } from "@/generated/avatar-frame-renderers";
import type { AvatarFrameItem } from "@/types/types";

export { avatarFrameRenderers };

export function supportsAvatarFrame(item: AvatarFrameItem): boolean {
  const renderer = avatarFrameRenderers[item.render_key];
  return Boolean(renderer && renderer.version === item.render_version
    && ("asset_hash" in renderer ? renderer.asset_hash : null) === item.asset_hash);
}

export function isIllustratedFrame(frame: string): boolean {
  return avatarFrameRenderers[frame]?.kind === "raster";
}
