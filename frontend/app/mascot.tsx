"use client";

type Mood = "idle" | "sleeping";

/**
 * The supplied beaver artwork, framed as a sticker so its dark backdrop reads
 * as part of the tile in both themes.
 */
export default function Mascot({
  size = 72,
  mood = "idle"
}: {
  size?: number;
  mood?: Mood;
}) {
  return (
    <span
      className={`mascot mascot-${mood}`}
      style={{ width: size, height: size }}
      aria-hidden="true"
    >
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img src="/mascot.png" alt="" width={size} height={size} draggable={false} />
    </span>
  );
}
