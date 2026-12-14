import { Injectable, UnauthorizedException, ForbiddenException, BadRequestException } from '@nestjs/common';

const SAFE_USER_FIELDS = { id: true, email: true, firstName: true, lastName: true, role: true, createdAt: true } as const;
const ASSIGNABLE_ROLES = ['Admin', 'Team Member', 'Client', 'Analyst', 'Growth Manager', 'Talent', 'Marketer'];
import { PrismaService } from '../prisma.service';

@Injectable()
export class AdminService {
  constructor(private prisma: PrismaService) {}

  /**
   * Platform admins are the accounts whose email is in PLATFORM_ADMIN_EMAILS (the same list the web
   * app checks first). Every merchant has role "Admin" and roles can be edited, so a role is never
   * an admin check. Fails closed when the list is empty.
   */
  async verifySuperAdmin(userId: string) {
    if (!userId) throw new UnauthorizedException('Sign in required');
    const user = await this.prisma.user.findUnique({ where: { id: userId } });
    if (!user) throw new UnauthorizedException('User not found');
    const allowed = (process.env.PLATFORM_ADMIN_EMAILS || '')
      .split(',')
      .map((e) => e.trim().toLowerCase())
      .filter(Boolean);
    if (!user.email || !allowed.includes(user.email.toLowerCase())) {
      throw new ForbiddenException('Platform admin access required');
    }
    return user;
  }

  async getPlatformStats(adminId: string) {
    await this.verifySuperAdmin(adminId);

    const [totalUsers, activeSubscriptions, invoices, systemLogs] = await Promise.all([
      this.prisma.user.count(),
      this.prisma.subscription.count({ where: { status: 'active' } }),
      this.prisma.invoice.findMany({ where: { status: 'paid' }, select: { amount: true } }),
      this.prisma.systemLog.count({ where: { category: 'ai_usage' } }),
    ]);

    const mrr = invoices.reduce((sum, inv) => sum + inv.amount, 0) / 100; // Assuming amounts are in cents

    return {
      totalUsers,
      activeSubscriptions,
      mrr,
      aiOperations: systemLogs,
    };
  }

  async getUsers(adminId: string) {
    await this.verifySuperAdmin(adminId);
    return this.prisma.user.findMany({
      orderBy: { createdAt: 'desc' },
      take: 100, // Limiting for dashboard view
      select: SAFE_USER_FIELDS, // never password hashes, tokens or keys
    });
  }

  async updateUserRole(adminId: string, targetUserId: string, newRole: string) {
    await this.verifySuperAdmin(adminId);
    // Account roles only. Platform admin is granted through PLATFORM_ADMIN_EMAILS, never a role.
    if (!ASSIGNABLE_ROLES.includes(newRole)) {
      throw new BadRequestException(`Role must be one of: ${ASSIGNABLE_ROLES.join(', ')}`);
    }

    const user = await this.prisma.user.update({
      where: { id: targetUserId },
      data: { role: newRole },
      select: SAFE_USER_FIELDS,
    });

    await this.logSystemEvent('audit', 'system', `Admin ${adminId} changed user ${targetUserId} role to ${newRole}`);
    return user;
  }

  async getSubscriptions(adminId: string) {
    await this.verifySuperAdmin(adminId);
    return this.prisma.subscription.findMany({
      include: { user: { select: { email: true, firstName: true, lastName: true } } },
      orderBy: { createdAt: 'desc' },
      take: 100,
    });
  }

  async getSystemLogs(adminId: string, category?: string) {
    await this.verifySuperAdmin(adminId);
    return this.prisma.systemLog.findMany({
      where: category && category !== 'all' ? { category } : undefined,
      orderBy: { createdAt: 'desc' },
      take: 200,
    });
  }

  async logSystemEvent(level: string, category: string, message: string, metadata?: any) {
    const data: any = { level, category, message };
    if (metadata) {
      data.metadata = metadata;
    }

    return this.prisma.systemLog.create({ data });
  }
}
