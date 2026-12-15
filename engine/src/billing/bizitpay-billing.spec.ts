import { periodEndFrom, planPaymentProblem, statusFromBizitpay, PLAN_PAYMENT_TYPE } from './bizitpay-billing';

const pending = { subscriptionId: 'sub_1', userId: 'user_1', amount: 15000, currency: 'ngn' };
const paid = (over: Record<string, unknown> = {}, meta: Record<string, unknown> = {}) => ({
  status: 'completed',
  amount: 15000,
  currency: 'NGN',
  reference: 'cp_x',
  subscriptionId: 'bp_sub',
  metadata: { type: PLAN_PAYMENT_TYPE, engine_subscription_id: 'sub_1', user_id: 'user_1', ...meta },
  ...over,
});

describe('planPaymentProblem', () => {
  it('accepts a completed payment for this checkout', () => {
    expect(planPaymentProblem(paid(), pending)).toBeNull();
  });
  it('waits while unpaid', () => {
    expect(planPaymentProblem(paid({ status: 'pending' }), pending)).toBe('not_paid:pending');
    expect(planPaymentProblem(null, pending)).toBe('not_found');
  });
  it('rejects payments for something else, someone else, or too little', () => {
    expect(planPaymentProblem(paid({}, { type: 'deal_purchase' }), pending)).toBe('not_a_plan_payment');
    expect(planPaymentProblem(paid({}, { user_id: 'user_2' }), pending)).toBe('wrong_checkout');
    expect(planPaymentProblem(paid({}, { engine_subscription_id: 'sub_2' }), pending)).toBe('wrong_checkout');
    expect(planPaymentProblem(paid({ currency: 'USD' }), pending)).toBe('wrong_currency');
    expect(planPaymentProblem(paid({ amount: '14000' }), pending)).toBe('underpaid');
  });
});

describe('statusFromBizitpay / periodEndFrom', () => {
  it('maps statuses', () => {
    expect(statusFromBizitpay('active')).toBe('active');
    expect(statusFromBizitpay('past_due')).toBe('past_due');
    expect(statusFromBizitpay('cancelled')).toBe('canceled');
  });
  it("uses BizitPay's period end, else one month", () => {
    const from = new Date('2026-12-15T10:00:00Z');
    expect(periodEndFrom({ id: 'x', status: 'active', amount: 1, currency: 'NGN', currentPeriodEnd: '2027-01-15T10:00:00Z' }, from).toISOString()).toBe('2027-01-15T10:00:00.000Z');
    expect(periodEndFrom(null, from).getUTCMonth()).toBe(0);
  });
});
