import { Button, Card, CardContent, CardHeader, CardTitle } from '@databricks/appkit-ui/react';
import { Minus, Plus, ShoppingBag, ShoppingCart, Trash2, TriangleAlert } from 'lucide-react';
import { useState } from 'react';
import { Link, useNavigate } from 'react-router';
import { toast } from 'sonner';
import { LoyaltyTierBadge } from '@/components/badges';
import { ProductArt, PromoBadge } from '@/components/product';
import { ApiError, checkoutApi } from '@/lib/api';
import { effectivePrice, money } from '@/lib/format';
import { useApp } from '@/lib/store';
import { invalidateFetchCache } from '@/lib/useFetch';

const UNAVAILABLE_HINT =
  'Checkout is temporarily unavailable while the orders system is being recovered. Your cart is safe.';

export function CartPage() {
  const { cart, features, updateQuantity, clearCart, refreshCart, refreshAccount } = useApp();
  const [placing, setPlacing] = useState(false);
  const [checkoutError, setCheckoutError] = useState('');
  const navigate = useNavigate();

  const checkout = async () => {
    setPlacing(true);
    setCheckoutError('');
    try {
      const result = await checkoutApi();
      toast.success(
        result.points_earned
          ? `${result.message} You earned ${result.points_earned} loyalty points.`
          : result.message,
      );
      invalidateFetchCache('/api/orders');
      invalidateFetchCache('/api/shop/');
      invalidateFetchCache('/api/insights');
      await refreshCart();
      if (features.loyalty_active) await refreshAccount();
      navigate('/orders');
    } catch (e) {
      // The backend returns 503 with a `detail` when the orders table is missing (PITR recovery).
      const isUnavailable = e instanceof ApiError && e.status === 503;
      const message = isUnavailable ? UNAVAILABLE_HINT : (e as Error).message;
      setCheckoutError(message);
      toast.error(message);
      await refreshCart();
    } finally {
      setPlacing(false);
    }
  };

  if (cart.items.length === 0) {
    return (
      <div className="flex flex-col items-center gap-4 py-20 text-center">
        <ShoppingBag className="h-12 w-12 text-muted-foreground" />
        <h1 className="text-2xl font-bold">Your cart is empty</h1>
        <Button asChild>
          <Link to="/shop">Continue shopping</Link>
        </Button>
      </div>
    );
  }

  const blocked = cart.items.some((i) => !i.in_stock);
  return (
    <div className="grid gap-8 lg:grid-cols-[2fr_1fr]">
      <div className="space-y-3">
        <div className="flex items-center justify-between">
          <h1 className="flex items-center gap-2 text-2xl font-bold">
            <ShoppingCart className="h-6 w-6" /> Your cart
          </h1>
          <Button variant="ghost" size="sm" onClick={() => void clearCart()}>
            <Trash2 className="h-4 w-4" /> Clear cart
          </Button>
        </div>
        {cart.items.map((item) => (
          <Card key={item.id} className="py-3">
            <CardContent className="flex flex-wrap items-center gap-4 px-4">
              <ProductArt category={item.category} className="h-16 w-16 rounded-lg shrink-0" />
              <div className="min-w-0 flex-1">
                <Link to={`/product/${item.id}`} className="font-semibold hover:text-primary">
                  {item.name}
                </Link>
                <div className="flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
                  <span>{money(effectivePrice(item))} each</span>
                  <PromoBadge text={item.badge_text} discount={item.discount_pct} />
                </div>
                {!item.in_stock && (
                  <div className="text-sm text-destructive">Only {item.stock} in stock. Lower the quantity to check out.</div>
                )}
              </div>
              <div className="flex items-center gap-1">
                <Button
                  variant="outline"
                  size="icon"
                  aria-label={`Decrease ${item.name}`}
                  onClick={() => void updateQuantity(item.id, item.cart_quantity - 1)}
                >
                  <Minus className="h-4 w-4" />
                </Button>
                <span className="w-8 text-center tabular-nums">{item.cart_quantity}</span>
                <Button
                  variant="outline"
                  size="icon"
                  aria-label={`Increase ${item.name}`}
                  onClick={() => void updateQuantity(item.id, item.cart_quantity + 1)}
                >
                  <Plus className="h-4 w-4" />
                </Button>
              </div>
              <div className="w-24 text-right font-semibold tabular-nums">{money(item.line_total)}</div>
              <Button
                variant="ghost"
                size="icon"
                aria-label={`Remove ${item.name}`}
                onClick={() => void updateQuantity(item.id, 0)}
              >
                <Trash2 className="h-4 w-4" />
              </Button>
            </CardContent>
          </Card>
        ))}
      </div>

      <Card className="h-fit">
        <CardHeader>
          <CardTitle>Order summary</CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="flex justify-between">
            <span>Items</span>
            <span className="tabular-nums">{cart.item_count}</span>
          </div>
          {features.loyalty_active && (
            <div className="flex items-center justify-between gap-2">
              <span>Loyalty points</span>
              <span className="flex items-center gap-2 tabular-nums">
                +{cart.total_points_earned ?? 0}
                {cart.loyalty_tier && <LoyaltyTierBadge tier={cart.loyalty_tier} />}
              </span>
            </div>
          )}
          <div className="flex justify-between text-lg font-bold">
            <span>Total</span>
            <span className="tabular-nums">{money(cart.subtotal)}</span>
          </div>
          {blocked && (
            <p className="flex items-start gap-2 text-sm text-destructive">
              <TriangleAlert className="mt-0.5 h-4 w-4 shrink-0" /> Some items exceed current stock.
            </p>
          )}
          {checkoutError && (
            <p role="alert" className="flex items-start gap-2 rounded-md border border-destructive/40 p-3 text-sm text-destructive">
              <TriangleAlert className="mt-0.5 h-4 w-4 shrink-0" /> {checkoutError}
            </p>
          )}
          <Button className="w-full" size="lg" disabled={placing || blocked} onClick={() => void checkout()}>
            {placing ? 'Placing order…' : 'Place order'}
          </Button>
        </CardContent>
      </Card>
    </div>
  );
}
