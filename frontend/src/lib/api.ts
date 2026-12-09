/**
 * Typed adapter over the FastAPI endpoints in server/routes/*. Paths and response keys are
 * the backend's; this file only adds types and error handling. FastAPI errors are `{detail}`:
 * a string for HTTPException, or a list of validation items for 422 responses.
 */

export interface Promotion {
  badge_text?: string | null;
  discount_pct?: number | null;
  sale_price?: number | null;
}

export interface Product extends Promotion {
  id: number;
  name: string;
  price: number;
  category: string;
  stock: number;
  reorder_level?: number | null;
  warehouse?: string | null;
  description?: string | null;
  avg_rating: number;
  review_count: number;
  loyalty_points_earned?: number;
}

export interface Review {
  id?: number;
  rating: number;
  title?: string | null;
  comment: string;
  review_date: string | null;
  reviewer: string;
  verified_purchase?: boolean;
}

export interface ProductDetail {
  product: Product;
  reviews: Review[];
}

export interface ProductList {
  products: Product[];
  categories: string[];
  total: number;
}

export interface Featured {
  top_rated: Product[];
  best_sellers: Product[];
  best_sellers_unavailable: boolean;
  reviews_unavailable: boolean;
  promo_deals: Product[];
  total_products: number;
  total_categories: number;
}

export interface CartItem extends Product {
  cart_quantity: number;
  line_total: number;
  in_stock: boolean;
}

export interface Cart {
  items: CartItem[];
  subtotal: number;
  item_count: number;
  total_points_earned?: number;
  loyalty_tier?: string;
}

export interface Order {
  id: number;
  product: string;
  quantity: number;
  total: number;
  currency: string;
  order_date: string;
  status: string;
  priority?: string | null;
}

export interface CheckoutResult {
  message: string;
  order_ids: number[];
  points_earned?: number;
}

export interface Account {
  id: number;
  name: string;
  email: string;
  loyalty_points?: number;
  email_verified?: boolean;
  loyalty_tier?: string;
  loyalty_total_earned?: number;
  loyalty_enrolled_at?: string;
}

export interface Features {
  reviews_active: boolean;
  review_posting_active: boolean;
  loyalty_active: boolean;
  exchange_rates_active: boolean;
  order_priority_active: boolean;
  email_verified_active: boolean;
  orders_available: boolean;
  order_items_available: boolean;
  promotions_active: boolean;
  demand_active: boolean;
  insights_active: boolean;
}

export const NO_FEATURES: Features = {
  reviews_active: false,
  review_posting_active: false,
  loyalty_active: false,
  exchange_rates_active: false,
  order_priority_active: false,
  email_verified_active: false,
  orders_available: false,
  order_items_available: false,
  promotions_active: false,
  demand_active: false,
  insights_active: false,
};

export type RuntimeLocation = 'local' | 'docker' | 'production';

export interface Runtime {
  backend: RuntimeLocation;
  database: {
    location: 'local-docker' | 'local-pglite' | 'lakebase';
    project: string | null;
    branch: string | null;
  };
}

export interface ProductInsight {
  product_id: number;
  name: string;
  category: string;
  price: number;
  units_sold: number;
  revenue: number;
  order_count: number;
  units_sold_30d: number;
  revenue_30d: number;
  sales_rank: number;
  stock_on_hand: number;
  reorder_level: number;
  stock_status: 'out' | 'low' | 'ok';
  avg_rating: number;
  review_count: number;
  refreshed_at: string;
}

export interface Insights {
  available: boolean;
  products: ProductInsight[];
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
  }
}

function errorMessage(data: unknown, status: number): string {
  if (data && typeof data === 'object' && 'detail' in data) {
    const detail = (data as { detail: unknown }).detail;
    if (typeof detail === 'string') return detail;
    if (Array.isArray(detail)) {
      const parts = detail.map((item) => {
        const msg = item && typeof item === 'object' && 'msg' in item ? String(item.msg) : '';
        const loc =
          item && typeof item === 'object' && 'loc' in item && Array.isArray(item.loc)
            ? item.loc.filter((part: unknown) => part !== 'body').join('.')
            : '';
        return loc ? `${loc}: ${msg}` : msg;
      });
      const message = parts.filter(Boolean).join('; ');
      if (message) return message;
    }
  }
  return `Request failed (${status})`;
}

export async function api<T>(path: string, init?: { method?: string; body?: unknown }): Promise<T> {
  const res = await fetch(path, {
    method: init?.method ?? 'GET',
    headers: init?.body !== undefined ? { 'Content-Type': 'application/json' } : undefined,
    body: init?.body !== undefined ? JSON.stringify(init.body) : undefined,
  });
  const text = await res.text();
  let data: unknown = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = null;
    }
  }
  if (!res.ok) throw new ApiError(res.status, errorMessage(data, res.status));
  return data as T;
}

export function postReview(productId: number, body: { rating: number; title: string; comment: string }) {
  return api<{ id: number }>(`/api/shop/products/${productId}/reviews`, { method: 'POST', body });
}

export function addToCartApi(productId: number, quantity = 1) {
  return api<{ message: string; cart_quantity?: number }>('/api/cart/add', {
    method: 'POST',
    body: { product_id: productId, quantity },
  });
}

export function updateCartApi(productId: number, quantity: number) {
  return api<{ message: string; cart_quantity?: number }>('/api/cart/update', {
    method: 'POST',
    body: { product_id: productId, quantity },
  });
}

export function clearCartApi() {
  return api<{ message: string }>('/api/cart/clear', { method: 'POST' });
}

export function checkoutApi() {
  return api<CheckoutResult>('/api/orders/checkout', { method: 'POST' });
}
