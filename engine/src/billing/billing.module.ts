import { Module } from '@nestjs/common';
import { BillingService } from './billing.service';
import { BillingController } from './billing.controller';
import { PrismaService } from '../prisma.service';
import { StripeService } from './providers/stripe.service';
import { BizitpayService } from './providers/bizitpay.service';

@Module({
  controllers: [BillingController],
  providers: [BillingService, PrismaService, StripeService, BizitpayService],
  exports: [BillingService],
})
export class BillingModule {}

