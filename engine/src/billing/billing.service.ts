import { Injectable, Logger, BadRequestException, NotFoundException } from '@nestjs/common';
import { PrismaService } from '../prisma.service';
import { StripeService } from './providers/stripe.service';
import { PaystackService } from './providers/paystack.service';
import { FlutterwaveService } from './providers/flutterwave.service';
import { BizitpayService } from './providers/bizitpay.service';
import { PLAN_PAYMENT_TYPE, periodEndFrom, planPaymentProblem, statusFromBizitpay } from './bizitpay-billing';

const PAYMENTS_UNAVAILABLE = "Paying for a plan isn't available right now. Please try again later.";

/**
 * Current subscription plans (decided 2026-12-11). Naira first, via Paystack;
 * US dollars via Stripe. Keep in step with dima/src/lib/plans.ts.
 * The marketplace fee (Starter 10%, Growth 5%) is charged on creator and
 * bounty payments, not here. Enterprise is agreed per customer.
 */
const CURRENT_PLANS = [
  { name: 'Starter', price: 15000, currency: 'ngn', interval: 'month', description: 'For new and small businesses getting their first steady customers.' },
  { name: 'Starter', price: 15, currency: 'usd', interval: 'month', description: 'For new and small businesses getting their first steady customers.' },
  { name: 'Growth', price: 40000, currency: 'ngn', interval: 'month', description: 'For businesses running several campaigns with a team of creators.' },
  { name: 'Growth', price: 35, currency: 'usd', interval: 'month', description: 'For businesses running several campaigns with a team of creators.' },
] as const;

function isCurrentPlan(plan: { name: string; currency: string; interval: string }): boolean {
  return CURRENT_PLANS.some((p) => p.name === plan.name && p.currency === plan.currency && p.interval === plan.interval);
}

@Injectable()
export class BillingService {
  private readonly logger = new Logger(BillingService.name);

  constructor(
    private prisma: PrismaService,
    private stripeService: StripeService,
    private paystackService: PaystackService,
    private flutterwaveService: FlutterwaveService,
    private bizitpayService: BizitpayService,
  ) {}

  // ─── Plans ──────────────────────────────────────────────────────────────────

  async getPlans() {
    const plans = await this.prisma.subscriptionPlan.findMany({
      where: { OR: CURRENT_PLANS.map((p) => ({ name: p.name, currency: p.currency, interval: p.interval })) },
      orderBy: { price: 'asc' },
    });
    return plans.map(p => ({ ...p, features: JSON.parse(p.features) }));
  }

  /**
   * Makes sure the current plans exist with the current prices. Runs on every
   * start, so a price change here reaches existing databases. Older plans are
   * left in place (existing subscriptions point at them) but are no longer
   * listed or sold.
   */
  async seedDefaultPlans() {
    for (const p of CURRENT_PLANS) {
      const existing = await this.prisma.subscriptionPlan.findFirst({
        where: { name: p.name, currency: p.currency, interval: p.interval },
      });
      const data = { ...p, features: JSON.stringify([]) };
      if (existing) {
        await this.prisma.subscriptionPlan.update({ where: { id: existing.id }, data });
      } else {
        await this.prisma.subscriptionPlan.create({ data });
      }
    }
    this.logger.log('Subscription plans are up to date.');
  }

  // ─── Subscription ────────────────────────────────────────────────────────────

  /** The plan the user is on: an active (or past-due) one first; an unpaid checkout only if there's nothing else. */
  async getSubscription(userId: string) {
    const current = await this.prisma.subscription.findFirst({
      where: { userId, status: { in: ['active', 'past_due'] } },
      include: { plan: true },
      orderBy: { createdAt: 'desc' },
    });
    if (current) return current;
    return this.prisma.subscription.findFirst({
      where: { userId, status: 'incomplete' },
      include: { plan: true },
      orderBy: { createdAt: 'desc' },
    });
  }

  // ─── Coupons ─────────────────────────────────────────────────────────────────

  async validateCoupon(code: string) {
    const coupon = await this.prisma.coupon.findUnique({ where: { code } });
    if (!coupon || !coupon.isActive) throw new BadRequestException('Invalid or expired coupon code.');
    if (coupon.maxUses && coupon.timesUsed >= coupon.maxUses) throw new BadRequestException('Coupon has reached its usage limit.');
    return coupon;
  }

  applyDiscount(price: number, coupon: { percentOff?: number | null; amountOff?: number | null }): number {
    if (coupon.percentOff) return price * (1 - coupon.percentOff / 100);
    if (coupon.amountOff) return Math.max(0, price - coupon.amountOff);
    return price;
  }

  // ─── Checkout ────────────────────────────────────────────────────────────────

  async createCheckout(opts: {
    userId: string;
    userEmail: string;
    userName: string;
    planId: string;
    provider: 'stripe' | 'paystack' | 'flutterwave' | 'bizitpay';
    couponCode?: string;
    successUrl: string;
    cancelUrl: string;
    returnUrl: string;
  }) {
    const plan = await this.prisma.subscriptionPlan.findUnique({ where: { id: opts.planId } });
    if (!plan || !isCurrentPlan(plan)) throw new NotFoundException('Plan not found.');
    // Naira plans are paid through BizitPay ("paystack" is the older name the web app still sends),
    // US-dollar plans by card with Stripe.
    const provider = opts.provider === 'paystack' ? 'bizitpay' : opts.provider;
    const expectedProvider = plan.currency === 'ngn' ? 'bizitpay' : 'stripe';
    if (provider !== expectedProvider) {
      throw new BadRequestException(
        plan.currency === 'ngn' ? 'Naira plans are paid through BizitPay.' : 'US-dollar plans are paid by card.',
      );
    }

    await this.ensureUser(opts.userId, opts.userEmail, opts.userName);

    let finalPrice = plan.price;
    let coupon: any = null;
    if (opts.couponCode) {
      coupon = await this.validateCoupon(opts.couponCode);
      finalPrice = this.applyDiscount(finalPrice, coupon);
    }

    // For free plan — auto-subscribe
    if (finalPrice === 0) {
      const sub = await this.prisma.subscription.create({
        data: {
          userId: opts.userId, planId: opts.planId,
          status: 'active', provider: 'none',
          currentPeriodEnd: new Date(Date.now() + 30 * 24 * 60 * 60 * 1000),
        },
      });
      if (coupon) await this.prisma.coupon.update({ where: { id: coupon.id }, data: { timesUsed: { increment: 1 } } });
      return { type: 'free', subscriptionId: sub.id };
    }

    if (provider === 'bizitpay') {
      if (!this.bizitpayService.configured()) throw new BadRequestException(PAYMENTS_UNAVAILABLE);
      // Unpaid checkouts the user walked away from are replaced by this one.
      await this.prisma.subscription.deleteMany({ where: { userId: opts.userId, status: 'incomplete' } });
      const sub = await this.prisma.subscription.create({
        data: { userId: opts.userId, planId: plan.id, status: 'incomplete', provider: 'bizitpay' },
      });
      try {
        const { checkoutUrl, reference } = await this.bizitpayService.initializeRecurring({
          amount: finalPrice,
          currency: plan.currency,
          callbackUrl: opts.returnUrl,
          planName: plan.name,
          customerEmail: opts.userEmail?.includes('@') ? opts.userEmail : undefined,
          customerName: opts.userName || undefined,
          metadata: {
            type: PLAN_PAYMENT_TYPE,
            user_id: opts.userId,
            engine_subscription_id: sub.id,
            plan_id: plan.id,
            expected_amount: String(finalPrice),
            ...(coupon ? { coupon_id: String(coupon.id) } : {}),
          },
        });
        // Until it is paid, the row remembers its checkout reference.
        await this.prisma.subscription.update({ where: { id: sub.id }, data: { providerSubscriptionId: reference } });
        return { type: 'redirect', url: checkoutUrl, reference, provider: 'bizitpay' };
      } catch (err) {
        await this.prisma.subscription.delete({ where: { id: sub.id } }).catch(() => null);
        this.logger.error(`BizitPay checkout failed: ${String(err)}`);
        throw new BadRequestException(PAYMENTS_UNAVAILABLE);
      }
    }

    // Stripe has a pretend checkout for local development; never offer it in production.
    if (this.stripeService.isMock() && process.env.NODE_ENV === 'production') throw new BadRequestException(PAYMENTS_UNAVAILABLE);

    if (provider === 'stripe') {
      const { url, sessionId } = await this.stripeService.createCheckoutSession({
        planName: plan.name, priceUnitAmount: finalPrice,
        currency: plan.currency, interval: plan.interval as 'month' | 'year',
        userId: opts.userId, successUrl: opts.successUrl, cancelUrl: opts.cancelUrl,
      });
      return { type: 'redirect', url, sessionId, provider: 'stripe' };
    }

    throw new BadRequestException('Invalid payment provider.');
  }

  /**
   * Accounts live in the web app; billing keeps its own copy so subscriptions can point at it.
   * Created (or its email refreshed) when the user starts a checkout.
   */
  private async ensureUser(userId: string, email?: string, name?: string) {
    const realEmail = email && email.includes('@') && !email.startsWith('no-email@') ? email.trim().toLowerCase() : null;
    const [firstName, ...rest] = String(name || '').trim().split(/\s+/);
    const fallbackEmail = `${userId}@users.monigrot.invalid`;
    const data = { firstName: firstName || null, lastName: rest.join(' ') || null };
    try {
      await this.prisma.user.upsert({
        where: { id: userId },
        create: { id: userId, email: realEmail ?? fallbackEmail, ...data },
        update: realEmail ? { email: realEmail } : {},
      });
    } catch {
      // The email is already on another billing record: keep this account under its own id.
      await this.prisma.user.upsert({
        where: { id: userId },
        create: { id: userId, email: fallbackEmail, ...data },
        update: {},
      });
    }
  }

  // ─── Invoices ────────────────────────────────────────────────────────────────

  async getInvoices(userId: string) {
    return this.prisma.invoice.findMany({
      where: { userId },
      include: { payments: true, subscription: { include: { plan: true } } },
      orderBy: { createdAt: 'desc' },
    });
  }

  // ─── Webhook Handlers ────────────────────────────────────────────────────────

  async handleStripeWebhook(payload: Buffer, sig: string) {
    const event = this.stripeService.constructEvent(payload, sig);
    if (!event) {
      this.logger.warn('Received invalid Stripe webhook.');
      return { ok: false };
    }

    this.logger.log(`Stripe event received: ${event.type}`);

    switch (event.type) {
      case 'checkout.session.completed': {
        const session = event.data.object as any;
        const userId = session.client_reference_id;
        if (!userId) break;

        await this.prisma.subscription.updateMany({
          where: { userId, status: 'incomplete' },
          data: { status: 'active', providerSubscriptionId: session.subscription },
        });
        break;
      }
      case 'invoice.payment_succeeded': {
        const inv = event.data.object as any;
        const userId = inv.client_reference_id || inv.customer_email;
        if (!userId) break;

        const sub = await this.prisma.subscription.findFirst({ where: { providerSubscriptionId: inv.subscription } });
        if (sub) {
          const dbInvoice = await this.prisma.invoice.create({
            data: {
              userId: sub.userId,
              subscriptionId: sub.id,
              amount: inv.amount_paid / 100,
              currency: inv.currency,
              status: 'paid',
              pdfUrl: inv.invoice_pdf,
            },
          });
          await this.prisma.payment.create({
            data: {
              invoiceId: dbInvoice.id,
              amount: inv.amount_paid / 100,
              provider: 'stripe',
              status: 'succeeded',
              transactionId: inv.id,
            },
          });
        }
        break;
      }
      case 'invoice.payment_failed': {
        const inv = event.data.object as any;
        const sub = await this.prisma.subscription.findFirst({ where: { providerSubscriptionId: inv.subscription } });
        if (sub) {
          await this.prisma.subscription.update({ where: { id: sub.id }, data: { status: 'past_due' } });
          this.logger.warn(`Subscription ${sub.id} set to past_due after failed payment.`);
        }
        break;
      }
      case 'customer.subscription.deleted': {
        const stripeSub = event.data.object as any;
        await this.prisma.subscription.updateMany({
          where: { providerSubscriptionId: stripeSub.id },
          data: { status: 'canceled' },
        });
        break;
      }
    }
    return { ok: true };
  }

  async handlePaystackWebhook(payload: string, hash: string) {
    if (!this.paystackService.verifyWebhookSignature(payload, hash)) {
      this.logger.warn('Invalid Paystack webhook signature.');
      return { ok: false };
    }
    const event = JSON.parse(payload);
    this.logger.log(`Paystack event: ${event.event}`);

    if (event.event === 'charge.success') {
      const { reference, amount, currency, metadata } = event.data;
      const userId = metadata?.userId;
      if (!userId) return { ok: false };

      const sub = await this.prisma.subscription.findFirst({ where: { userId, status: 'incomplete' } });
      if (sub) {
        await this.prisma.subscription.update({ where: { id: sub.id }, data: { status: 'active', providerSubscriptionId: reference } });
        const dbInvoice = await this.prisma.invoice.create({
          data: { userId, subscriptionId: sub.id, amount: amount / 100, currency, status: 'paid' },
        });
        await this.prisma.payment.create({
          data: { invoiceId: dbInvoice.id, amount: amount / 100, provider: 'paystack', status: 'succeeded', transactionId: reference },
        });
      }
    }
    return { ok: true };
  }

  async handleFlutterwaveWebhook(payload: string, hash: string) {
    if (!this.flutterwaveService.verifyWebhookSignature(hash)) {
      this.logger.warn('Invalid Flutterwave webhook signature.');
      return { ok: false };
    }
    const event = JSON.parse(payload);
    this.logger.log(`Flutterwave event: ${event.event}`);

    if (event.event === 'charge.completed' && event.data.status === 'successful') {
      const { id, amount, currency, meta } = event.data;
      const userId = meta?.userId;
      if (!userId) return { ok: false };

      const sub = await this.prisma.subscription.findFirst({ where: { userId, status: 'incomplete' } });
      if (sub) {
        await this.prisma.subscription.update({ where: { id: sub.id }, data: { status: 'active', providerSubscriptionId: String(id) } });
        const dbInvoice = await this.prisma.invoice.create({
          data: { userId, subscriptionId: sub.id, amount, currency, status: 'paid' },
        });
        await this.prisma.payment.create({
          data: { invoiceId: dbInvoice.id, amount, provider: 'flutterwave', status: 'succeeded', transactionId: String(id) },
        });
      }
    }
    return { ok: true };
  }

  // ─── BizitPay plan payments ──────────────────────────────────────────────────

  /**
   * Activates the plan a BizitPay checkout paid for. Called when the merchant comes back from
   * checkout (with their userId) and from BizitPay's payment webhook. Safe to call repeatedly.
   */
  async syncBizitpayPayment(reference: string, expectedUserId?: string) {
    const ref = String(reference || '').trim();
    if (!ref) return { status: 'not_found' as const };

    const alreadyPaid = await this.prisma.payment.findFirst({
      where: { provider: 'bizitpay', transactionId: ref },
      include: { invoice: { include: { subscription: { include: { plan: true } } } } },
    });
    if (alreadyPaid) {
      const sub = alreadyPaid.invoice.subscription;
      if (expectedUserId && sub?.userId !== expectedUserId) return { status: 'not_found' as const };
      return { status: 'active' as const, plan: sub?.plan?.name ?? null };
    }

    const pending = await this.prisma.subscription.findFirst({
      where: { provider: 'bizitpay', status: 'incomplete', providerSubscriptionId: ref },
      include: { plan: true },
    });
    if (!pending || (expectedUserId && pending.userId !== expectedUserId)) return { status: 'not_found' as const };

    const payment = await this.bizitpayService.getPayment(ref);
    const meta = payment?.metadata || {};
    const expectedAmount = Number(meta.expected_amount ?? pending.plan.price);
    const problem = planPaymentProblem(payment, {
      subscriptionId: pending.id,
      userId: pending.userId,
      amount: Number.isFinite(expectedAmount) ? expectedAmount : pending.plan.price,
      currency: pending.plan.currency,
    });
    if (problem) {
      if (problem.startsWith('not_paid')) return { status: 'pending' as const };
      this.logger.warn(`BizitPay payment ${ref} not accepted for plan: ${problem}`);
      return { status: 'rejected' as const };
    }

    const bizitpaySubId = payment!.subscriptionId || null;
    const bizitpaySub = bizitpaySubId ? await this.bizitpayService.getSubscription(bizitpaySubId).catch(() => null) : null;
    const now = new Date();
    const periodEnd = periodEndFrom(bizitpaySub, now);
    const paidAmount = Number(payment!.amount);

    // A new plan replaces the old one; the old BizitPay plan stops renewing.
    const replaced = await this.prisma.subscription.findMany({
      where: { userId: pending.userId, status: { in: ['active', 'past_due'] }, id: { not: pending.id } },
    });

    let activated = false;
    await this.prisma.$transaction(async (tx) => {
      const claimed = await tx.subscription.updateMany({
        where: { id: pending.id, status: 'incomplete' },
        data: { status: 'active', providerSubscriptionId: bizitpaySubId ?? ref, currentPeriodEnd: periodEnd },
      });
      if (claimed.count === 0) return; // another request activated it first
      activated = true;
      if (replaced.length) {
        await tx.subscription.updateMany({ where: { id: { in: replaced.map((r) => r.id) } }, data: { status: 'canceled' } });
      }
      const invoice = await tx.invoice.create({
        data: { userId: pending.userId, subscriptionId: pending.id, amount: paidAmount, currency: pending.plan.currency, status: 'paid' },
      });
      await tx.payment.create({
        data: { invoiceId: invoice.id, amount: paidAmount, provider: 'bizitpay', status: 'succeeded', transactionId: ref },
      });
      if (meta.coupon_id) {
        await tx.coupon.update({ where: { id: String(meta.coupon_id) }, data: { timesUsed: { increment: 1 } } });
      }
    });

    if (activated) {
      for (const old of replaced) {
        if (old.provider === 'bizitpay' && old.providerSubscriptionId) {
          await this.bizitpayService.cancelSubscription(old.providerSubscriptionId).catch((err) =>
            this.logger.error(`Could not stop renewal of BizitPay subscription ${old.providerSubscriptionId}: ${String(err)}`),
          );
        }
      }
      this.logger.log(`Plan ${pending.plan.name} active for user ${pending.userId} until ${periodEnd.toISOString()}`);
    }
    return { status: 'active' as const, plan: pending.plan.name };
  }

  /**
   * Follows a BizitPay subscription after a renewal, failed renewal or cancellation webhook:
   * re-reads it from BizitPay and mirrors its status and paid period.
   */
  async syncBizitpaySubscription(bizitpaySubscriptionId: string) {
    const id = String(bizitpaySubscriptionId || '').trim();
    if (!id) return { status: 'not_found' as const };
    const local = await this.prisma.subscription.findFirst({
      where: { provider: 'bizitpay', providerSubscriptionId: id },
      include: { plan: true },
    });
    if (!local) return { status: 'not_found' as const };

    const remote = await this.bizitpayService.getSubscription(id);
    if (!remote) return { status: 'not_found' as const };

    // A plan we already replaced stays canceled whatever BizitPay says.
    const status = local.status === 'canceled' ? 'canceled' : statusFromBizitpay(remote.status);
    const periodEnd = remote.currentPeriodEnd ? new Date(remote.currentPeriodEnd) : local.currentPeriodEnd;
    const renewed =
      status === 'active' &&
      !!periodEnd &&
      !!local.currentPeriodEnd &&
      periodEnd.getTime() > local.currentPeriodEnd.getTime() + 24 * 3600 * 1000;

    await this.prisma.$transaction(async (tx) => {
      await tx.subscription.update({ where: { id: local.id }, data: { status, currentPeriodEnd: periodEnd } });
      if (renewed) {
        const renewalRef = `renewal:${id}:${periodEnd!.toISOString().slice(0, 10)}`;
        const exists = await tx.payment.findFirst({ where: { provider: 'bizitpay', transactionId: renewalRef } });
        if (!exists) {
          const amount = Number(remote.amount);
          const invoice = await tx.invoice.create({
            data: { userId: local.userId, subscriptionId: local.id, amount, currency: local.plan.currency, status: 'paid' },
          });
          await tx.payment.create({
            data: { invoiceId: invoice.id, amount, provider: 'bizitpay', status: 'succeeded', transactionId: renewalRef },
          });
        }
      }
    });
    return { status };
  }

  // ─── Stripe Portal ────────────────────────────────────────────────────────────

  async createStripePortalSession(userId: string, returnUrl: string) {
    const sub = await this.prisma.subscription.findFirst({
      where: { userId, provider: 'stripe' },
      orderBy: { createdAt: 'desc' },
    });
    const customerId = sub?.providerSubscriptionId || 'mock_customer';
    return this.stripeService.createPortalSession(customerId, returnUrl);
  }
}
