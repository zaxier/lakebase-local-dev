import { Badge, Button, Card, CardContent } from '@databricks/appkit-ui/react';
import {
  Dumbbell,
  Home as HomeIcon,
  Laptop,
  Mountain,
  PenLine,
  Shirt,
  ShoppingCart,
  Star,
  Tag,
} from 'lucide-react';
import { useEffect, useRef } from 'react';
import { Link } from 'react-router';
import type { Product } from '@/lib/api';
import { effectivePrice, money } from '@/lib/format';
import { useApp } from '@/lib/store';
import { TONE } from '@/lib/tones';
import { prefetch } from '@/lib/useFetch';

/** One style per seeded category; unknown categories fall back to a neutral slate tile. */
const CATEGORY_STYLE: Record<string, { icon: typeof Tag; gradient: string }> = {
  Electronics: { icon: Laptop, gradient: 'from-sky-500 to-blue-700' },
  Clothing: { icon: Shirt, gradient: 'from-violet-500 to-purple-700' },
  Home: { icon: HomeIcon, gradient: 'from-emerald-500 to-green-700' },
  Sports: { icon: Dumbbell, gradient: 'from-rose-500 to-red-700' },
  Outdoors: { icon: Mountain, gradient: 'from-amber-500 to-orange-700' },
  Stationery: { icon: PenLine, gradient: 'from-teal-500 to-cyan-700' },
};

export function ProductArt({ category, className = '' }: { category: string; className?: string }) {
  const style = CATEGORY_STYLE[category] ?? { icon: Tag, gradient: 'from-slate-500 to-slate-700' };
  const Icon = style.icon;
  return (
    <div
      className={`bg-gradient-to-br ${style.gradient} flex items-center justify-center text-white/90 ${className}`}
      aria-hidden="true"
    >
      <Icon className="h-1/3 w-1/3" strokeWidth={1.5} />
    </div>
  );
}

export function Stars({ rating, size = 'h-4 w-4' }: { rating: number; size?: string }) {
  return (
    <span className="inline-flex" aria-label={`${Number(rating).toFixed(1)} out of 5 stars`}>
      {[1, 2, 3, 4, 5].map((i) => (
        <Star
          key={i}
          className={`${size} ${i <= Math.round(rating) ? 'fill-amber-400 text-amber-400' : 'text-muted-foreground/40'}`}
        />
      ))}
    </span>
  );
}

/** Stock status against the product's reorder level, not a fixed threshold. */
export function StockBadge({ stock, reorderLevel }: { stock: number; reorderLevel?: number | null }) {
  if (stock <= 0) return <Badge variant="destructive">Sold out</Badge>;
  if (reorderLevel != null && stock <= reorderLevel) {
    return <Badge className={TONE.warning}>Only {stock} left</Badge>;
  }
  return <Badge className={TONE.success}>In stock</Badge>;
}

export function PromoBadge({ text, discount }: { text?: string | null; discount?: number | null }) {
  if (!text && discount == null) return null;
  return (
    <Badge className="bg-rose-600 text-white hover:bg-rose-600 gap-1">
      {text || 'Sale'}
      {discount != null && <span>-{Math.round(Number(discount))}%</span>}
    </Badge>
  );
}

export function PriceDisplay({ product, size = 'text-lg' }: { product: Product; size?: string }) {
  const onSale = product.sale_price != null;
  return (
    <span className={`inline-flex items-baseline gap-2 font-bold tabular-nums ${size}`}>
      <span className={onSale ? 'text-rose-600 dark:text-rose-400' : undefined}>
        {money(effectivePrice(product))}
      </span>
      {onSale && <span className="text-sm font-normal text-muted-foreground line-through">{money(product.price)}</span>}
    </span>
  );
}

export function ProductCard({ product }: { product: Product }) {
  const { addToCart } = useApp();
  const hoverTimer = useRef<number | null>(null);
  const productApiPath = `/api/shop/products/${product.id}`;

  const cancelHoverPrefetch = () => {
    if (hoverTimer.current !== null) {
      window.clearTimeout(hoverTimer.current);
      hoverTimer.current = null;
    }
  };

  const schedulePrefetch = () => {
    cancelHoverPrefetch();
    hoverTimer.current = window.setTimeout(() => {
      hoverTimer.current = null;
      prefetch(productApiPath);
    }, 120);
  };

  useEffect(() => cancelHoverPrefetch, []);

  return (
    <Card className="overflow-hidden flex flex-col py-0 gap-0">
      <Link
        to={`/product/${product.id}`}
        onMouseEnter={schedulePrefetch}
        onMouseLeave={cancelHoverPrefetch}
        onFocus={() => prefetch(productApiPath)}
        className="relative block"
      >
        <ProductArt category={product.category} className="h-36 w-full" />
        <div className="absolute top-2 left-2 flex flex-col gap-1 items-start">
          <PromoBadge text={product.badge_text} discount={product.discount_pct} />
        </div>
      </Link>
      <CardContent className="flex flex-col gap-2 p-4 flex-1">
        <div className="text-xs uppercase tracking-wide text-muted-foreground">{product.category}</div>
        <Link
          to={`/product/${product.id}`}
          onMouseEnter={schedulePrefetch}
          onMouseLeave={cancelHoverPrefetch}
          onFocus={() => prefetch(productApiPath)}
          className="font-semibold leading-tight hover:text-primary"
        >
          {product.name}
        </Link>
        {product.review_count > 0 ? (
          <div className="flex items-center gap-1 text-xs text-muted-foreground">
            <Stars rating={product.avg_rating} size="h-3.5 w-3.5" /> ({product.review_count})
          </div>
        ) : (
          <div className="text-xs text-muted-foreground">No reviews yet</div>
        )}
        <div className="mt-auto flex items-center justify-between gap-2 pt-2">
          <PriceDisplay product={product} />
        </div>
        <div className="flex items-center justify-between gap-2">
          <StockBadge stock={product.stock} reorderLevel={product.reorder_level} />
          {product.loyalty_points_earned ? (
            <span className="text-xs text-muted-foreground">+{product.loyalty_points_earned} pts</span>
          ) : null}
        </div>
        <Button size="sm" disabled={product.stock <= 0} onClick={() => void addToCart(product.id, product.name)}>
          <ShoppingCart className="h-4 w-4" /> Add to cart
        </Button>
      </CardContent>
    </Card>
  );
}

export function ProductGrid({ products }: { products: Product[] }) {
  return (
    <div className="grid gap-4 grid-cols-1 sm:grid-cols-2 lg:grid-cols-4">
      {products.map((p) => (
        <ProductCard key={p.id} product={p} />
      ))}
    </div>
  );
}
