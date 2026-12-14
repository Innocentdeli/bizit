import { ForbiddenException, ServiceUnavailableException } from '@nestjs/common';
import { Reflector } from '@nestjs/core';
import { InternalSecretGuard } from './internal-secret.guard';

function ctx(headers: Record<string, string>, isPublic = false) {
  const reflector = { getAllAndOverride: () => isPublic } as unknown as Reflector;
  const context = {
    getHandler: () => undefined,
    getClass: () => undefined,
    switchToHttp: () => ({ getRequest: () => ({ headers }) }),
  } as never;
  return { guard: new InternalSecretGuard(reflector), context };
}

describe('InternalSecretGuard', () => {
  const env = { ...process.env };
  afterEach(() => {
    process.env = { ...env };
  });

  it('lets the web server through with the shared secret (and the previous one during rotation)', () => {
    process.env.PULSE_INTERNAL_SECRET = 'current-secret';
    process.env.PULSE_INTERNAL_SECRET_PREVIOUS = 'old-secret';
    expect(ctx({ 'x-internal-secret': 'current-secret' }).guard.canActivate(ctx({ 'x-internal-secret': 'current-secret' }).context)).toBe(true);
    const old = ctx({ 'x-internal-secret': 'old-secret' });
    expect(old.guard.canActivate(old.context)).toBe(true);
  });

  it.each([{}, { 'x-internal-secret': 'wrong' }, { 'x-internal-secret': '' }])('refuses %p', (headers) => {
    process.env.PULSE_INTERNAL_SECRET = 'current-secret';
    const { guard, context } = ctx(headers as Record<string, string>);
    expect(() => guard.canActivate(context)).toThrow(ForbiddenException);
  });

  it('fails closed when no secret is configured', () => {
    delete process.env.PULSE_INTERNAL_SECRET;
    delete process.env.PULSE_INTERNAL_SECRET_PREVIOUS;
    delete process.env.ENGINE_ALLOW_UNAUTHENTICATED_INTERNAL;
    const { guard, context } = ctx({ 'x-internal-secret': 'anything' });
    expect(() => guard.canActivate(context)).toThrow(ServiceUnavailableException);
  });

  it('leaves @Public routes (health, signed provider webhooks) open', () => {
    process.env.PULSE_INTERNAL_SECRET = 'current-secret';
    const { guard, context } = ctx({}, true);
    expect(guard.canActivate(context)).toBe(true);
  });
});
