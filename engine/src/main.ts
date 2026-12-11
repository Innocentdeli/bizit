import { NestFactory } from '@nestjs/core';
import { AppModule } from './app.module';
import { BillingService } from './billing/billing.service';

async function bootstrap() {
  const app = await NestFactory.create(AppModule, { rawBody: true });
  app.enableCors({
    origin: [
      'https://monigrot.com',
      'https://www.monigrot.com',
      'https://engine.monigrot.com',
      'http://localhost:3000',
      'http://127.0.0.1:3000',
    ],
    credentials: true,
  });
  await app.listen(process.env.PORT ?? 3001, process.env.HOST ?? '127.0.0.1');

  // Seed default subscription plans on startup
  const billingService = app.get(BillingService);
  await billingService.seedDefaultPlans();
}
bootstrap();
