import {
  CanActivate,
  ExecutionContext,
  ForbiddenException,
  Injectable,
  Logger,
  ServiceUnavailableException,
  SetMetadata,
} from '@nestjs/common';
import { Reflector } from '@nestjs/core';
import { timingSafeEqual } from 'crypto';

export const IS_PUBLIC = 'isPublicRoute';
/** Marks a route callable without the internal secret (health check, signed provider webhooks). */
export const Public = () => SetMetadata(IS_PUBLIC, true);

function secrets(): string[] {
  // The same shared server secret as Pulse; a previous value is accepted during rotation.
  return [process.env.PULSE_INTERNAL_SECRET, process.env.PULSE_INTERNAL_SECRET_PREVIOUS].filter(
    (s): s is string => Boolean(s),
  );
}

function matches(given: string, expected: string): boolean {
  const a = Buffer.from(given);
  const b = Buffer.from(expected);
  return a.length === b.length && timingSafeEqual(a, b);
}

/**
 * The engine is a private backend: only the MoniGrot web server may call it, with the shared
 * secret in X-Internal-Secret. Its routes trust user ids sent in the request, so an open route is
 * an open account. Fails closed (503) when the secret isn't configured, unless
 * ENGINE_ALLOW_UNAUTHENTICATED_INTERNAL=1 (local development only).
 */
@Injectable()
export class InternalSecretGuard implements CanActivate {
  private readonly logger = new Logger(InternalSecretGuard.name);

  constructor(private readonly reflector: Reflector) {}

  canActivate(ctx: ExecutionContext): boolean {
    const isPublic = this.reflector.getAllAndOverride<boolean>(IS_PUBLIC, [ctx.getHandler(), ctx.getClass()]);
    if (isPublic) return true;

    const configured = secrets();
    if (configured.length === 0) {
      if (process.env.ENGINE_ALLOW_UNAUTHENTICATED_INTERNAL === '1') return true;
      this.logger.error('PULSE_INTERNAL_SECRET is not configured; refusing request');
      throw new ServiceUnavailableException('This service is temporarily unavailable.');
    }
    const req = ctx.switchToHttp().getRequest<{ headers: Record<string, string | string[] | undefined> }>();
    const header = req.headers['x-internal-secret'];
    const given = Array.isArray(header) ? header[0] : header;
    if (!given || !configured.some((s) => matches(given, s))) throw new ForbiddenException('Forbidden');
    return true;
  }
}
