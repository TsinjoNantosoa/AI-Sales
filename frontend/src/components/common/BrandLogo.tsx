import { cn } from "@/lib/utils";
import logoFull from "@/assets/branding/ai-sales-logo.svg";
import logoOnLight from "@/assets/branding/ai-sales-logo-on-light.webp";
import logoMark from "@/assets/branding/ai-sales-mark.svg";

export const BRAND_NAME = "AI Sales Assistant";

type BrandLogoVariant = "full" | "mark";
type BrandLogoSize = "sm" | "md" | "lg";

export interface BrandLogoProps {
  variant?: BrandLogoVariant;
  size?: BrandLogoSize;
  className?: string;
  /** Navigation logos should load immediately (default). */
  priority?: boolean;
  /** `height` keeps a navbar-safe max height without stretching the asset. */
  constrain?: "width" | "height";
  /** Page background: the white lettering becomes dark in light mode. */
  followTheme?: boolean;
}

const FULL_WIDTH: Record<BrandLogoSize, string> = {
  sm: "w-[min(100%,10.5rem)]",
  md: "w-[min(100%,12.25rem)]",
  lg: "w-[min(100%,17.5rem)] max-sm:w-[min(100%,13.75rem)]",
};

const MARK_BOX: Record<BrandLogoSize, string> = {
  sm: "h-7 w-7",
  md: "h-8 w-8",
  lg: "h-10 w-10",
};

export function BrandLogo({
  variant = "full",
  size = "md",
  className,
  priority = true,
  constrain = "width",
  followTheme = false,
}: BrandLogoProps) {
  const isMark = variant === "mark";
  const heightFit = !isMark && constrain === "height";
  const images = isMark
    ? [{ src: logoMark, visibility: "" }]
    : followTheme
      ? [
          { src: logoOnLight, visibility: "dark:hidden" },
          { src: logoFull, visibility: "hidden dark:block" },
        ]
      : [{ src: logoFull, visibility: "" }];

  return (
    <div
      className={cn(
        "shrink-0 leading-none",
        isMark ? MARK_BOX[size] : heightFit ? "w-auto" : FULL_WIDTH[size],
        className,
      )}
    >
      {images.map(({ src, visibility }) => (
        <img
          key={src}
          src={src}
          alt={BRAND_NAME}
          width={isMark ? 200 : 1024}
          height={isMark ? 231 : 338}
          className={cn(
            "block object-contain",
            isMark
              ? "h-full w-full"
              : heightFit
                ? "h-full w-auto max-w-full"
                : "h-auto w-full",
            visibility,
          )}
          draggable={false}
          decoding="async"
          fetchPriority={priority ? "high" : "auto"}
          loading={priority ? "eager" : "lazy"}
        />
      ))}
    </div>
  );
}
