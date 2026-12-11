import { Injectable } from '@nestjs/common';
import { PrismaService } from '../prisma.service';

@Injectable()
export class MarketingService {
  constructor(private prisma: PrismaService) {}

  // ─── Ad Campaigns ─────────────────────────────────────────────────────────
  async getAdCampaigns(userId: string) {
    return this.prisma.adCampaign.findMany({
      where: { userId },
      orderBy: { createdAt: 'desc' },
    });
  }

  async createAdCampaign(userId: string, data: any) {
    return this.prisma.adCampaign.create({
      data: {
        userId,
        name: data.name,
        platform: data.platform,
        budget: parseFloat(data.budget) || 0,
        status: data.status || 'draft',
        startDate: data.startDate ? new Date(data.startDate) : null,
        endDate: data.endDate ? new Date(data.endDate) : null,
        impressions: Number(data.impressions) || 0,
        clicks: Number(data.clicks) || 0,
        conversions: Number(data.conversions) || 0,
        spent: Number(data.spent) || 0,
        revenue: Number(data.revenue) || 0,
      },
    });
  }

  async updateAdCampaign(id: string, data: any) {
    return this.prisma.adCampaign.update({ where: { id }, data });
  }

  async deleteAdCampaign(id: string) {
    return this.prisma.adCampaign.delete({ where: { id } });
  }

  // ─── Email Campaigns ──────────────────────────────────────────────────────
  async getEmailCampaigns(userId: string) {
    return this.prisma.emailCampaign.findMany({
      where: { userId },
      orderBy: { createdAt: 'desc' },
    });
  }

  async createEmailCampaign(userId: string, data: any) {
    return this.prisma.emailCampaign.create({
      data: {
        userId,
        subject: data.subject,
        body: data.body,
        audience: data.audience || 'all',
        status: 'draft',
      },
    });
  }

  async sendEmailCampaign(id: string) {
    return this.prisma.emailCampaign.update({
      where: { id },
      data: {
        status: 'sent',
        sentAt: new Date(),
      },
    });
  }

  // ─── Social Posts ─────────────────────────────────────────────────────────
  async getSocialPosts(userId: string) {
    return this.prisma.socialPost.findMany({
      where: { userId },
      orderBy: { createdAt: 'desc' },
    });
  }

  async createSocialPost(userId: string, data: any) {
    return this.prisma.socialPost.create({
      data: {
        userId,
        content: data.content,
        platforms: data.platforms,
        scheduledAt: data.scheduledAt ? new Date(data.scheduledAt) : null,
        status: data.scheduledAt ? 'scheduled' : 'draft',
        imageUrl: data.imageUrl || null,
      },
    });
  }

  async publishSocialPost(id: string) {
    return this.prisma.socialPost.update({
      where: { id },
      data: {
        status: 'published',
        publishedAt: new Date(),
        likes: 0,
        shares: 0,
      },
    });
  }

  async deleteSocialPost(id: string) {
    return this.prisma.socialPost.delete({ where: { id } });
  }
}
