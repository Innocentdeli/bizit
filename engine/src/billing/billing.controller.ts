import { Public } from '../common/internal-secret.guard';
import {
  Controller, Get, Post, Body, Param, Req, Headers,
  HttpCode, Logger,
} from '@nestjs/common';
import type { RawBodyRequest } from '@nestjs/common';
import type { Request } from 'express';
import { BillingService } from './billing.service';

/** The web app's address. Production must set FRONTEND_URL; localhost is only for development. */
function frontendUrl(): string {
  const url = (process.env.FRONTEND_URL || '').replace(/\/+$/, '');
  if (url) return url;
  if (process.env.NODE_ENV === 'production') return 'https://monigrot.com';
  return 'http://localhost:3000';
}

@Controller('billing')
export class BillingController {
  private readonly logger = new Logger(BillingController.name);

  constructor(private readonly billingService: BillingService) {}

  // ─── Plans ────────────────────────────────────────────────────────────────────

  @Get('plans')
  getPlans() {
    return this.billingService.getPlans();
  }

  // ─── Subscription ─────────────────────────────────────────────────────────────

  @Get('subscription/:userId')
  getSubscription(@Param('userId') userId: string) {
    return this.billingService.getSubscription(userId);
  }

  // ─── Invoices ─────────────────────────────────────────────────────────────────

  @Get('invoices/:userId')
  getInvoices(@Param('userId') userId: string) {
    return this.billingService.getInvoices(userId);
  }

  // ─── Coupon Validation ────────────────────────────────────────────────────────

  @Post('coupon/validate')
  validateCoupon(@Body() body: { code: string }) {
    return this.billingService.validateCoupon(body.code);
  }

  // ─── Checkout ─────────────────────────────────────────────────────────────────

  @Post('checkout')
  createCheckout(
    @Body() body: {
      userId: string;
      userEmail: string;
      userName: string;
      planId: string;
      provider: 'stripe' | 'paystack' | 'flutterwave' | 'bizitpay';
      couponCode?: string;
    },
  ) {
    const baseUrl = frontendUrl();
    return this.billingService.createCheckout({
      ...body,
      successUrl: `${baseUrl}/portal/billing?success=1`,
      cancelUrl: `${baseUrl}/portal/billing?canceled=1`,
      // BizitPay adds ?reference=…&status=… itself; the billing page then confirms the payment.
      returnUrl: `${baseUrl}/portal/billing`,
    });
  }

  // ─── BizitPay (called by the web app: checkout return + forwarded webhooks) ────

  @Post('bizitpay/payments/:reference/sync')
  @HttpCode(200)
  syncBizitpayPayment(@Param('reference') reference: string, @Body() body: { userId?: string }) {
    return this.billingService.syncBizitpayPayment(reference, body?.userId || undefined);
  }

  @Post('bizitpay/subscriptions/:id/sync')
  @HttpCode(200)
  syncBizitpaySubscription(@Param('id') id: string) {
    return this.billingService.syncBizitpaySubscription(id);
  }

  // ─── Stripe Customer Portal ───────────────────────────────────────────────────

  @Post('portal/:userId')
  createPortalSession(@Param('userId') userId: string) {
    const baseUrl = frontendUrl();
    return this.billingService.createStripePortalSession(userId, `${baseUrl}/portal/billing`);
  }

  // ─── Webhooks ─────────────────────────────────────────────────────────────────

  @Public() // provider webhook: verified by its Stripe signature
  @Post('webhook/stripe')
  @HttpCode(200)
  async stripeWebhook(
    @Req() req: RawBodyRequest<Request>,
    @Headers('stripe-signature') sig: string,
  ) {
    const raw = req.rawBody || Buffer.from(JSON.stringify(req.body));
    return this.billingService.handleStripeWebhook(raw, sig);
  }

  @Public() // provider webhook: verified by its Paystack signature
  @Post('webhook/paystack')
  @HttpCode(200)
  async paystackWebhook(
    @Req() req: RawBodyRequest<Request>,
    @Headers('x-paystack-signature') hash: string,
  ) {
    const raw = req.rawBody?.toString() || JSON.stringify(req.body);
    return this.billingService.handlePaystackWebhook(raw, hash);
  }

  @Public() // provider webhook: verified by its Flutterwave hash
  @Post('webhook/flutterwave')
  @HttpCode(200)
  async flutterwaveWebhook(
    @Req() req: RawBodyRequest<Request>,
    @Headers('verif-hash') hash: string,
  ) {
    const raw = req.rawBody?.toString() || JSON.stringify(req.body);
    return this.billingService.handleFlutterwaveWebhook(raw, hash);
  }
}
