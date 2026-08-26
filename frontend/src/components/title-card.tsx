import Link from "next/link";
import { Star } from "lucide-react";
import type { Title } from "@/types/types";
import { TYPE_LABELS } from "@/types/types";

interface TitleCardProps {
  title: Title;
}

export function TitleCard({ title }: TitleCardProps) {
  const cover = title.cover_image || `https://placehold.co/300x420/1e1e2e/f97316?text=No+Cover`;
  const typeLabel = title.type ? TYPE_LABELS[title.type] ?? title.type : "Манга";
  const genre = title.genres?.[0]?.name ?? "";

  return (
    <Link href={`/title/${title.id}`} className="group block">
      <div className="card hover:border-primary/50 transition-all duration-200 hover:shadow-lg hover:shadow-primary/10">
        {/* Cover */}
        <div className="relative aspect-[3/4] overflow-hidden">
          <img
            src={cover}
            alt={title.title}
            className="w-full h-full object-cover group-hover:scale-105 transition-transform duration-300"
            loading="lazy"
          />
          {/* Rating badge */}
          <div className="absolute top-2 left-2 bg-black/70 backdrop-blur-sm rounded px-1.5 py-0.5 flex items-center gap-1">
            <Star className="w-3 h-3 text-yellow-400 fill-yellow-400" />
            <span className="text-xs font-bold text-yellow-400">{title.rating.toFixed(1)}</span>
          </div>
          {/* Type badge */}
          <div className="absolute top-2 right-2 bg-primary/90 rounded px-1.5 py-0.5">
            <span className="text-xs font-bold text-white">{typeLabel}</span>
          </div>
        </div>

        {/* Info */}
        <div className="p-2">
          <h3 className="text-sm font-medium line-clamp-2 leading-tight group-hover:text-primary transition-colors">
            {title.title}
          </h3>
          {genre && <p className="text-xs text-muted-foreground mt-1">{genre}</p>}
        </div>
      </div>
    </Link>
  );
}