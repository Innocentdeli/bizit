import type { BizitpayPayment, BizitpaySubscription } from './providers/bizitpay.service';

/** Marks a BizitPay checkout as a MoniGrot plan payment (set by us when the checkout starts). */
export const PLAN_PAYMENT_TYPE = 'monigrot_plan';

export interface PendingPlanCheckout {
  subscriptionId: string; // our engine Subscription row
  userId: string;
  amount: number;
  currency: string;
}

/**
 * Why a BizitPay payment can't activate this pending plan, or null when it can.
 * Everything is checked against BizitPay's own record of the payment.
 */
export function planPaymentProblem(payment: BizitpayPayment | null, pending: PendingPlanCheckout): string | null {
  if (!payment) return 'not_found';
  if (payment.status !== 'completed') return `not_paid:${payment.status}`;
  const meta = payment.metadata || {};
  if (meta.type !== PLAN_PAYMENT_TYPE) return 'not_a_plan_payment';
  if (meta.engine_subscription_id !== pending.subscriptionId || meta.user_id !== pending.userId) return 'wrong_checkout';
  if ((payment.currency || '').toUpperCase() !== pending.currency.toUpperCase()) return 'wrong_currency';
  if (Number(payment.amount) + 0.01 < pending.amount) return 'underpaid';
  return null;
}

/** Our subscription status for a BizitPay subscription status. */
export function statusFromBizitpay(status: string): 'active' | 'past_due' | 'canceled' {
  if (status === 'active') return 'active';
  if (status === 'past_due') return 'past_due';
  return 'canceled';
}

/** When the paid period ends: BizitPay's date, else one month from `from`. */
export function periodEndFrom(sub: BizitpaySubscription | null, from: Date): Date {
  const end = sub?.currentPeriodEnd ? new Date(sub.currentPeriodEnd) : null;
  if (end && !Number.isNaN(end.getTime())) return end;
  const fallback = new Date(from);
  fallback.setMonth(fallback.getMonth() + 1);
  return fallback;
}
