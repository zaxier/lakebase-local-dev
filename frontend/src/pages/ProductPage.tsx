import {
  Badge,
  Button,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  Input,
  Label,
  Skeleton,
  Textarea,
} from '@databricks/appkit-ui/react';
import { ArrowLeft, BadgeCheck, Info, ShoppingCart, Star, TriangleAlert } from 'lucide-react';
import { useState, type ReactNode } from 'react';
import { Link, useParams } from 'react-router';
import { toast } from 'sonner';
import { StockBadge, ProductArt, PromoBadge, PriceDisplay, Stars } from '@/components/product';
import { postReview, type Product, type ProductDetail, type Review } from '@/lib/api';
import { formatDate } from '@/lib/format';
import { useApp } from '@/lib/store';
import { TONE } from '@/lib/tones';
import { invalidateFetchCache, useFetch } from '@/lib/useFetch';

export function ProductPage() {
  const { id = '' } = useParams();
  const { addToCart, features } = useApp();
  const { data, error, loading, reload } = useFetch<ProductDetail>(`/api/shop/products/${id}`);

  if (error) {
    return (
      <div className="space-y-4 py-10 text-center">
        <p className="text-destructive">{error}</p>
        <Button asChild variant="outline">
          <Link to="/shop">Back to shop</Link>
        </Button>
      </div>
    );
  }
  if (!data) return loading ? <Skeleton className="h-96" /> : null;
  const { product, reviews } = data;

  return (
    <div className="space-y-8">
      <Link to="/shop" className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
        <ArrowLeft className="h-4 w-4" /> Back to shop
      </Link>

      <div className="grid gap-8 md:grid-cols-2">
        <div className="relative">
          <ProductArt category={product.category} className="aspect-square w-full rounded-2xl" />
          <div className="absolute left-3 top-3">
            <PromoBadge text={product.badge_text} discount={product.discount_pct} />
          </div>
        </div>
        <div className="space-y-4">
          <div className="text-sm uppercase tracking-wide text-muted-foreground">{product.category}</div>
          <h1 className="text-3xl font-bold">{product.name}</h1>
          {product.review_count > 0 ? (
            <div className="flex items-center gap-2 text-sm text-muted-foreground">
              <Stars rating={product.avg_rating} /> {Number(product.avg_rating).toFixed(1)} ({product.review_count}{' '}
              {product.review_count === 1 ? 'review' : 'reviews'})
            </div>
          ) : (
            <div className="text-sm text-muted-foreground">No reviews yet</div>
          )}
          {product.description ? (
            <p className="text-muted-foreground">{product.description}</p>
          ) : (
            <p className="text-sm italic text-muted-foreground">No description has been added for this product.</p>
          )}
          <PriceDisplay product={product} size="text-3xl" />
          {product.loyalty_points_earned ? (
            <p className="text-sm text-muted-foreground">Earn {product.loyalty_points_earned} loyalty points</p>
          ) : null}
          <StockDetail product={product} />
          <Button size="lg" disabled={product.stock <= 0} onClick={() => void addToCart(product.id, product.name)}>
            <ShoppingCart className="h-4 w-4" /> Add to cart
          </Button>
        </div>
      </div>

      <div className="grid gap-8 lg:grid-cols-[2fr_1fr]">
        <ReviewList reviews={reviews} reviewsActive={features.reviews_active} />
        {features.review_posting_active ? (
          <ReviewForm productId={product.id} onPosted={reload} />
        ) : (
          <Card className="h-fit">
            <CardContent className="flex items-start gap-2 py-6 text-sm text-muted-foreground">
              <Info className="mt-0.5 h-4 w-4 shrink-0" /> Reviews can be posted once the reviews table is available.
            </CardContent>
          </Card>
        )}
      </div>
    </div>
  );
}

function StockDetail({ product }: { product: Product }) {
  const reorder = product.reorder_level;
  return (
    <div className="flex flex-wrap items-center gap-3">
      <StockBadge stock={product.stock} reorderLevel={reorder} />
      <span className="text-sm text-muted-foreground tabular-nums">
        {product.stock > 0 ? `${product.stock} in stock` : 'Currently unavailable'}
        {reorder != null && product.stock > 0 && product.stock <= reorder ? ` · reorder level ${reorder}` : ''}
      </span>
    </div>
  );
}

function ReviewList({ reviews, reviewsActive }: { reviews: Review[]; reviewsActive: boolean }) {
  return (
    <section className="space-y-4">
      <h2 className="text-xl font-semibold">Customer reviews ({reviews.length})</h2>
      {!reviewsActive && <Notice>Reviews are not enabled for this database yet.</Notice>}
      {reviewsActive && reviews.length === 0 && <Notice>No reviews yet. Be the first to review this product.</Notice>}
      <div className="space-y-3">
        {reviews.map((r, index) => (
          <Card key={r.id ?? `${r.reviewer}-${index}`} className="py-4 gap-2">
            <CardContent className="space-y-1 px-4">
              <div className="flex flex-wrap items-center gap-2">
                <Stars rating={r.rating} size="h-3.5 w-3.5" />
                {r.title && <span className="font-semibold">{r.title}</span>}
                {r.verified_purchase && (
                  <Badge className={`gap-1 ${TONE.success}`}>
                    <BadgeCheck className="h-3 w-3" /> Verified purchase
                  </Badge>
                )}
              </div>
              <p className="text-sm whitespace-pre-line">{r.comment}</p>
              <p className="text-xs text-muted-foreground">
                {r.reviewer}
                {r.review_date ? ` · ${formatDate(r.review_date)}` : ''}
              </p>
            </CardContent>
          </Card>
        ))}
      </div>
    </section>
  );
}

function Notice({ children }: { children: ReactNode }) {
  return (
    <p className="flex items-center gap-2 rounded-lg border border-dashed px-4 py-6 text-sm text-muted-foreground">
      <Info className="h-4 w-4 shrink-0" /> {children}
    </p>
  );
}

function ReviewForm({ productId, onPosted }: { productId: number; onPosted: () => void }) {
  const [rating, setRating] = useState(5);
  const [title, setTitle] = useState('');
  const [comment, setComment] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  const submit = async () => {
    setSaving(true);
    setError('');
    try {
      await postReview(productId, { rating, title: title.trim(), comment: comment.trim() });
      toast.success('Thanks for your review!');
      setTitle('');
      setComment('');
      invalidateFetchCache('/api/shop/');
      invalidateFetchCache('/api/insights');
      onPosted();
    } catch (e) {
      // 422 lists field problems; 404 and 503 arrive as a plain `detail` string.
      const message = (e as Error).message;
      setError(message);
      toast.error(message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <Card className="h-fit">
      <CardHeader>
        <CardTitle>Write a review</CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="space-y-1">
          <Label>Rating</Label>
          <div className="flex gap-1" role="radiogroup" aria-label="Rating">
            {[1, 2, 3, 4, 5].map((i) => (
              <button
                key={i}
                type="button"
                role="radio"
                aria-checked={rating === i}
                aria-label={`${i} ${i === 1 ? 'star' : 'stars'}`}
                onClick={() => setRating(i)}
                className="rounded p-0.5 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                <Star className={`h-6 w-6 ${i <= rating ? 'fill-amber-400 text-amber-400' : 'text-muted-foreground/40'}`} />
              </button>
            ))}
          </div>
        </div>
        <div className="space-y-1">
          <Label htmlFor="review-title">Title (optional)</Label>
          <Input id="review-title" value={title} maxLength={120} onChange={(e) => setTitle(e.target.value)} />
        </div>
        <div className="space-y-1">
          <Label htmlFor="review-comment">Review</Label>
          <Textarea
            id="review-comment"
            rows={4}
            maxLength={2000}
            value={comment}
            onChange={(e) => setComment(e.target.value)}
          />
        </div>
        {error && (
          <p role="alert" className="flex items-start gap-2 text-sm text-destructive">
            <TriangleAlert className="mt-0.5 h-4 w-4 shrink-0" /> {error}
          </p>
        )}
        <Button className="w-full" disabled={saving || !comment.trim()} onClick={() => void submit()}>
          {saving ? 'Posting…' : 'Post review'}
        </Button>
      </CardContent>
    </Card>
  );
}
