import { Injectable, Logger } from '@nestjs/common';

/** A BizitPay hosted-checkout payment, as BizitPay's verify endpoint reports it. */
export interface BizitpayPayment {
  status: string; // pending | processing | completed | failed | cancelled
  amount: number | string;
  currency: string;
  reference: string;
  paymentType?: string;
  subscriptionId?: string | null;
  metadata?: Record<string, unknown> | null;
}

/** A BizitPay recurring subscription (BizitPay charges the saved card each month). */
export interface BizitpaySubscription {
  id: string;
  status: string; // active | past_due | cancelled
  amount: number | string;
  currency: string;
  currentPeriodStart?: string | null;
  currentPeriodEnd?: string | null;
  metadata?: Record<string, unknown> | null;
}

export class BizitpayRequestError extends Error {
  constructor(readonly status: number, message: string) {
    super(message);
  }
}

/**
 * BizitPay merchant gateway (MoniGrot's own BizitPay key). Plans are paid through BizitPay's
 * hosted checkout as monthly recurring payments; BizitPay renews them and sends signed webhooks,
 * which the web app forwards here. Every webhook is only a hint: state is re-read from BizitPay.
 */
@Injectable()
export class BizitpayService {
  private readonly logger = new Logger(BizitpayService.name);

  configured(): boolean {
    return Boolean(process.env.BIZITPAY_API_URL && process.env.BIZITPAY_SECRET_KEY);
  }

  private async call<T>(path: string, init: { method?: string; body?: unknown } = {}): Promise<T> {
    const base = (process.env.BIZITPAY_API_URL || '').replace(/\/+$/, '');
    const key = process.env.BIZITPAY_SECRET_KEY || '';
    if (!base || !key) throw new BizitpayRequestError(503, 'BizitPay is not configured');
    const res = await fetch(`${base}/api/gateway${path}`, {
      method: init.method ?? 'GET',
      headers: { Authorization: `Bearer ${key}`, 'Content-Type': 'application/json' },
      body: init.body === undefined ? undefined : JSON.stringify(init.body),
    });
    const text = await res.text();
    let data: unknown = null;
    try {
      data = text ? JSON.parse(text) : null;
    } catch {
      data = null;
    }
    if (!res.ok) {
      const message = (data as { message?: unknown } | null)?.message;
      this.logger.warn(`BizitPay ${init.method ?? 'GET'} ${path} -> ${res.status}`);
      throw new BizitpayRequestError(res.status, typeof message === 'string' ? message : `BizitPay returned ${res.status}`);
    }
    return data as T;
  }

  initializeRecurring(opts: {
    amount: number;
    currency: string;
    callbackUrl: string;
    planName: string;
    customerEmail?: string;
    customerName?: string;
    metadata: Record<string, string>;
  }): Promise<{ checkoutUrl: string; reference: string }> {
    return this.call('/initialize', {
      method: 'POST',
      body: {
        amount: opts.amount,
        currency: opts.currency.toUpperCase(),
        callbackUrl: opts.callbackUrl,
        paymentType: 'recurring',
        interval: 'monthly',
        planName: opts.planName,
        description: `MoniGrot ${opts.planName} plan`,
        ...(opts.customerEmail ? { customerEmail: opts.customerEmail } : {}),
        ...(opts.customerName ? { customerName: opts.customerName } : {}),
        metadata: opts.metadata,
      },
    });
  }

  async getPayment(reference: string): Promise<BizitpayPayment | null> {
    try {
      return await this.call<BizitpayPayment>(`/verify/${encodeURIComponent(reference)}`);
    } catch (err) {
      if (err instanceof BizitpayRequestError && err.status === 404) return null;
      throw err;
    }
  }

  async getSubscription(id: string): Promise<BizitpaySubscription | null> {
    try {
      return await this.call<BizitpaySubscription>(`/subscriptions/${encodeURIComponent(id)}`);
    } catch (err) {
      if (err instanceof BizitpayRequestError && err.status === 404) return null;
      throw err;
    }
  }

  async cancelSubscription(id: string): Promise<void> {
    await this.call(`/subscriptions/${encodeURIComponent(id)}/cancel`, { method: 'POST' });
  }
}
