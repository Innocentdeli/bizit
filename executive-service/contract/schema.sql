-- CreateSchema
CREATE SCHEMA IF NOT EXISTS "public";

-- CreateTable
CREATE TABLE "User" (
    "id" TEXT NOT NULL,
    "email" TEXT NOT NULL,
    "passwordHash" TEXT,
    "firstName" TEXT,
    "lastName" TEXT,
    "businessName" TEXT,
    "businessCategory" TEXT,
    "role" TEXT NOT NULL DEFAULT 'Admin',
    "subscriptionTier" TEXT NOT NULL DEFAULT 'Free',
    "onboardingCompletedAt" TIMESTAMP(3),
    "tagline" TEXT,
    "brandTone" TEXT DEFAULT 'Authoritative & Data-Driven',
    "valueProposition" TEXT,
    "primaryColor" TEXT DEFAULT '#2563eb',
    "senderName" TEXT,
    "senderEmail" TEXT,
    "whatsappNumber" TEXT,
    "emailSignature" TEXT,
    "logoUrl" TEXT,
    "growthDnaData" TEXT,
    "growthDiagnosisData" TEXT,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,
    "activeWorkspaceId" TEXT,

    CONSTRAINT "User_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "Lead" (
    "id" TEXT NOT NULL,
    "name" TEXT NOT NULL,
    "company" TEXT NOT NULL,
    "email" TEXT,
    "phone" TEXT,
    "stage" TEXT NOT NULL DEFAULT 'New Lead',
    "value" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "source" TEXT,
    "tags" TEXT,
    "emailOptOut" BOOLEAN NOT NULL DEFAULT false,
    "emailOptOutAt" TIMESTAMP(3),
    "workspaceId" TEXT,
    "assigneeId" TEXT,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "Lead_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "Task" (
    "id" TEXT NOT NULL,
    "title" TEXT NOT NULL,
    "description" TEXT,
    "dueDate" TIMESTAMP(3),
    "status" TEXT NOT NULL DEFAULT 'pending',
    "leadId" TEXT NOT NULL,
    "assigneeId" TEXT,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "Task_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "Activity" (
    "id" TEXT NOT NULL,
    "type" TEXT NOT NULL,
    "content" TEXT NOT NULL,
    "leadId" TEXT NOT NULL,
    "authorId" TEXT NOT NULL,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "Activity_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "CopyDraft" (
    "id" TEXT NOT NULL,
    "userId" TEXT NOT NULL,
    "templateType" TEXT NOT NULL,
    "title" TEXT NOT NULL,
    "content" TEXT NOT NULL,
    "toneScore" INTEGER,
    "toneLabel" TEXT,
    "platform" TEXT,
    "brandTone" TEXT,
    "objective" TEXT,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "CopyDraft_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "Campaign" (
    "id" TEXT NOT NULL,
    "userId" TEXT NOT NULL,
    "workspaceId" TEXT,
    "name" TEXT NOT NULL,
    "platform" TEXT NOT NULL,
    "status" TEXT NOT NULL DEFAULT 'active',
    "budget" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "startDate" TIMESTAMP(3) NOT NULL,
    "endDate" TIMESTAMP(3),
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "Campaign_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "CampaignMetric" (
    "id" TEXT NOT NULL,
    "campaignId" TEXT NOT NULL,
    "date" TIMESTAMP(3) NOT NULL,
    "spend" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "impressions" INTEGER NOT NULL DEFAULT 0,
    "clicks" INTEGER NOT NULL DEFAULT 0,
    "conversions" INTEGER NOT NULL DEFAULT 0,
    "revenue" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "bounces" INTEGER NOT NULL DEFAULT 0,
    "churns" INTEGER NOT NULL DEFAULT 0,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "CampaignMetric_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "Workflow" (
    "id" TEXT NOT NULL,
    "userId" TEXT NOT NULL,
    "name" TEXT NOT NULL,
    "description" TEXT,
    "isActive" BOOLEAN NOT NULL DEFAULT false,
    "nodes" JSONB NOT NULL DEFAULT '[]',
    "edges" JSONB NOT NULL DEFAULT '[]',
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "Workflow_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "WorkflowExecution" (
    "id" TEXT NOT NULL,
    "workflowId" TEXT NOT NULL,
    "status" TEXT NOT NULL,
    "trigger" TEXT NOT NULL DEFAULT 'Manual',
    "durationMs" INTEGER NOT NULL DEFAULT 0,
    "startedAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "completedAt" TIMESTAMP(3),
    "logs" JSONB NOT NULL DEFAULT '[]',
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "WorkflowExecution_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "CommunityChannel" (
    "id" TEXT NOT NULL,
    "name" TEXT NOT NULL,
    "description" TEXT,
    "category" TEXT NOT NULL DEFAULT 'General',
    "isPrivate" BOOLEAN NOT NULL DEFAULT false,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "CommunityChannel_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "CommunityPost" (
    "id" TEXT NOT NULL,
    "channelId" TEXT NOT NULL,
    "authorId" TEXT NOT NULL,
    "title" TEXT,
    "content" TEXT NOT NULL,
    "isPinned" BOOLEAN NOT NULL DEFAULT false,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "CommunityPost_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "CommunityComment" (
    "id" TEXT NOT NULL,
    "postId" TEXT NOT NULL,
    "authorId" TEXT NOT NULL,
    "content" TEXT NOT NULL,
    "parentId" TEXT,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "CommunityComment_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "CommunityReaction" (
    "id" TEXT NOT NULL,
    "emoji" TEXT NOT NULL,
    "postId" TEXT,
    "commentId" TEXT,
    "authorId" TEXT NOT NULL,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "CommunityReaction_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "CommunityProfile" (
    "id" TEXT NOT NULL,
    "userId" TEXT NOT NULL,
    "bio" TEXT,
    "avatarUrl" TEXT,
    "xp" INTEGER NOT NULL DEFAULT 0,
    "level" INTEGER NOT NULL DEFAULT 1,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "CommunityProfile_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "Mentorship" (
    "id" TEXT NOT NULL,
    "mentorId" TEXT NOT NULL,
    "menteeId" TEXT NOT NULL,
    "status" TEXT NOT NULL DEFAULT 'pending',
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "Mentorship_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "Testimonial" (
    "id" TEXT NOT NULL,
    "name" TEXT NOT NULL,
    "role" TEXT NOT NULL,
    "company" TEXT,
    "quote" TEXT NOT NULL,
    "avatarUrl" TEXT,
    "rating" INTEGER NOT NULL DEFAULT 5,
    "isPublished" BOOLEAN NOT NULL DEFAULT true,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "Testimonial_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "Sequence" (
    "id" TEXT NOT NULL,
    "userId" TEXT NOT NULL,
    "name" TEXT NOT NULL,
    "description" TEXT,
    "channel" TEXT NOT NULL DEFAULT 'omnichannel',
    "status" TEXT NOT NULL DEFAULT 'active',
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "Sequence_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "SequenceStep" (
    "id" TEXT NOT NULL,
    "sequenceId" TEXT NOT NULL,
    "stepOrder" INTEGER NOT NULL DEFAULT 1,
    "channel" TEXT NOT NULL DEFAULT 'email',
    "delayDays" INTEGER NOT NULL DEFAULT 0,
    "delayHours" INTEGER NOT NULL DEFAULT 0,
    "subject" TEXT,
    "body" TEXT NOT NULL,
    "whatsappTemplate" TEXT,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "SequenceStep_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "SequenceEnrollment" (
    "id" TEXT NOT NULL,
    "sequenceId" TEXT NOT NULL,
    "leadId" TEXT NOT NULL,
    "status" TEXT NOT NULL DEFAULT 'active',
    "currentStep" INTEGER NOT NULL DEFAULT 1,
    "nextRunAt" TIMESTAMP(3),
    "lastSentAt" TIMESTAMP(3),
    "logs" JSONB NOT NULL DEFAULT '[]',
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "SequenceEnrollment_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "InternalMemo" (
    "id" TEXT NOT NULL,
    "userId" TEXT NOT NULL,
    "title" TEXT NOT NULL,
    "category" TEXT NOT NULL DEFAULT 'Executive',
    "priority" TEXT NOT NULL DEFAULT 'Normal',
    "targetAudience" TEXT NOT NULL DEFAULT 'All Team',
    "content" TEXT NOT NULL,
    "authorName" TEXT NOT NULL DEFAULT 'Executive Office',
    "acknowledgedCount" INTEGER NOT NULL DEFAULT 0,
    "isPinned" BOOLEAN NOT NULL DEFAULT false,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "InternalMemo_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "AffiliatePartner" (
    "id" TEXT NOT NULL,
    "userId" TEXT NOT NULL,
    "name" TEXT NOT NULL,
    "email" TEXT NOT NULL,
    "code" TEXT NOT NULL,
    "commissionType" TEXT NOT NULL DEFAULT 'percentage',
    "commissionRate" DOUBLE PRECISION NOT NULL DEFAULT 20.0,
    "status" TEXT NOT NULL DEFAULT 'active',
    "totalClicks" INTEGER NOT NULL DEFAULT 0,
    "totalConversions" INTEGER NOT NULL DEFAULT 0,
    "totalEarnings" DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    "pendingPayout" DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    "payoutMethod" TEXT DEFAULT 'Bank Wire / ACH',
    "payoutAccount" TEXT,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "AffiliatePartner_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "AffiliateReferral" (
    "id" TEXT NOT NULL,
    "affiliateId" TEXT NOT NULL,
    "customerName" TEXT NOT NULL,
    "customerEmail" TEXT NOT NULL,
    "dealValue" DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    "commissionEarned" DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    "status" TEXT NOT NULL DEFAULT 'approved',
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "AffiliateReferral_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "EmailCampaign" (
    "id" TEXT NOT NULL,
    "userId" TEXT NOT NULL,
    "title" TEXT NOT NULL,
    "subject" TEXT NOT NULL,
    "previewText" TEXT,
    "content" TEXT NOT NULL,
    "audienceSegment" TEXT NOT NULL DEFAULT 'all_contacts',
    "status" TEXT NOT NULL DEFAULT 'draft',
    "sentCount" INTEGER NOT NULL DEFAULT 0,
    "failedCount" INTEGER NOT NULL DEFAULT 0,
    "lastError" TEXT,
    "openCount" INTEGER NOT NULL DEFAULT 0,
    "clickCount" INTEGER NOT NULL DEFAULT 0,
    "scheduledAt" TIMESTAMP(3),
    "sentAt" TIMESTAMP(3),
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "EmailCampaign_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "TargetedAudienceList" (
    "id" TEXT NOT NULL,
    "userId" TEXT NOT NULL,
    "name" TEXT NOT NULL,
    "industry" TEXT NOT NULL,
    "geography" TEXT NOT NULL,
    "jobTitles" TEXT NOT NULL,
    "companySize" TEXT NOT NULL,
    "verifiedCount" INTEGER NOT NULL DEFAULT 500,
    "status" TEXT NOT NULL DEFAULT 'available',
    "price" DOUBLE PRECISION NOT NULL DEFAULT 149.0,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "TargetedAudienceList_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "GrowthLoopRun" (
    "id" TEXT NOT NULL,
    "userId" TEXT NOT NULL,
    "surgeTerm" TEXT NOT NULL,
    "pctChange" DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    "category" TEXT NOT NULL DEFAULT 'General',
    "emailSubject" TEXT NOT NULL,
    "emailBody" TEXT NOT NULL,
    "whatsappBody" TEXT NOT NULL,
    "campaignId" TEXT,
    "sequenceId" TEXT,
    "status" TEXT NOT NULL DEFAULT 'pending_review',
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "GrowthLoopRun_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "MarketGoal" (
    "id" TEXT NOT NULL,
    "userId" TEXT NOT NULL,
    "title" TEXT NOT NULL,
    "goalType" TEXT NOT NULL,
    "targetValue" DOUBLE PRECISION NOT NULL,
    "targetUnit" TEXT NOT NULL,
    "budgetTotal" DOUBLE PRECISION NOT NULL,
    "budgetCurrency" TEXT NOT NULL DEFAULT 'NGN',
    "targetAudience" TEXT NOT NULL,
    "businessCategory" TEXT NOT NULL,
    "deadline" TIMESTAMP(3) NOT NULL,
    "status" TEXT NOT NULL DEFAULT 'active',
    "cacCeiling" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "acquiredCount" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "budgetSpent" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "MarketGoal_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "GoalAllocation" (
    "id" TEXT NOT NULL,
    "goalId" TEXT NOT NULL,
    "channelType" TEXT NOT NULL,
    "channelName" TEXT NOT NULL,
    "budgetAllocated" DOUBLE PRECISION NOT NULL,
    "budgetSpent" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "status" TEXT NOT NULL DEFAULT 'active',
    "conversions" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "actualCac" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "GoalAllocation_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "GoalMetric" (
    "id" TEXT NOT NULL,
    "goalId" TEXT NOT NULL,
    "allocationId" TEXT,
    "channelType" TEXT NOT NULL,
    "date" TIMESTAMP(3) NOT NULL,
    "spend" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "impressions" INTEGER NOT NULL DEFAULT 0,
    "clicks" INTEGER NOT NULL DEFAULT 0,
    "conversions" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "cac" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "retentionRate" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "GoalMetric_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "DistributionOpportunity" (
    "id" TEXT NOT NULL,
    "goalId" TEXT NOT NULL,
    "channelType" TEXT NOT NULL,
    "channelName" TEXT NOT NULL,
    "matchScore" DOUBLE PRECISION NOT NULL,
    "estimatedCac" DOUBLE PRECISION NOT NULL,
    "estimatedReach" INTEGER NOT NULL,
    "reasoning" TEXT NOT NULL,
    "status" TEXT NOT NULL DEFAULT 'suggested',
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "DistributionOpportunity_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "ChannelPerformanceBenchmark" (
    "id" TEXT NOT NULL,
    "businessCategory" TEXT NOT NULL,
    "channelType" TEXT NOT NULL,
    "avgCac" DOUBLE PRECISION NOT NULL,
    "avgConversionRate" DOUBLE PRECISION NOT NULL,
    "avgReach" INTEGER NOT NULL,
    "sampleSize" INTEGER NOT NULL DEFAULT 1,
    "currency" TEXT NOT NULL DEFAULT 'NGN',
    "region" TEXT NOT NULL DEFAULT 'Nigeria',
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "ChannelPerformanceBenchmark_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "NetworkMarketer" (
    "id" TEXT NOT NULL,
    "name" TEXT NOT NULL,
    "email" TEXT NOT NULL,
    "type" TEXT NOT NULL,
    "categories" TEXT NOT NULL,
    "audienceSize" INTEGER NOT NULL DEFAULT 0,
    "audienceLocation" TEXT NOT NULL DEFAULT 'Nigeria',
    "commissionRate" DOUBLE PRECISION NOT NULL DEFAULT 10.0,
    "status" TEXT NOT NULL DEFAULT 'active',
    "totalCampaigns" INTEGER NOT NULL DEFAULT 0,
    "totalConversions" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "avgCac" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "totalEarnings" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "pendingPayout" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "NetworkMarketer_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "CrossBusinessPartnership" (
    "id" TEXT NOT NULL,
    "initiatorUserId" TEXT NOT NULL,
    "partnerUserId" TEXT NOT NULL,
    "partnershipType" TEXT NOT NULL,
    "description" TEXT NOT NULL,
    "commissionRate" DOUBLE PRECISION NOT NULL DEFAULT 5.0,
    "status" TEXT NOT NULL DEFAULT 'proposed',
    "totalReferrals" INTEGER NOT NULL DEFAULT 0,
    "totalRevenue" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "escrowDeposit" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "referralCode" TEXT,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "CrossBusinessPartnership_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "DistributionSyndicate" (
    "id" TEXT NOT NULL,
    "name" TEXT NOT NULL,
    "slug" TEXT NOT NULL,
    "tagline" TEXT,
    "leaderUserId" TEXT NOT NULL,
    "category" TEXT NOT NULL,
    "totalEarned" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "totalConversions" INTEGER NOT NULL DEFAULT 0,
    "vaultBalance" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "collateralStaked" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "status" TEXT NOT NULL DEFAULT 'active',
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "DistributionSyndicate_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "SyndicateMember" (
    "id" TEXT NOT NULL,
    "syndicateId" TEXT NOT NULL,
    "userId" TEXT NOT NULL,
    "role" TEXT NOT NULL DEFAULT 'Promoter',
    "splitPercent" DOUBLE PRECISION NOT NULL DEFAULT 20.0,
    "status" TEXT NOT NULL DEFAULT 'active',
    "joinedAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "SyndicateMember_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "SyndicateBountyClaim" (
    "id" TEXT NOT NULL,
    "syndicateId" TEXT NOT NULL,
    "bountyId" TEXT NOT NULL,
    "trackingCode" TEXT NOT NULL,
    "totalEarned" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "status" TEXT NOT NULL DEFAULT 'active',
    "claimedAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "SyndicateBountyClaim_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "ContributorReputation" (
    "id" TEXT NOT NULL,
    "userId" TEXT NOT NULL,
    "reputationScore" INTEGER NOT NULL DEFAULT 100,
    "tier" TEXT NOT NULL DEFAULT 'bronze',
    "verifiedSubmissionsCount" INTEGER NOT NULL DEFAULT 0,
    "rejectedSubmissionsCount" INTEGER NOT NULL DEFAULT 0,
    "accuracyRate" DOUBLE PRECISION NOT NULL DEFAULT 100.0,
    "autoApprovalEligible" BOOLEAN NOT NULL DEFAULT false,
    "badges" TEXT NOT NULL DEFAULT '[]',
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "ContributorReputation_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "AttestationCredential" (
    "id" TEXT NOT NULL,
    "userId" TEXT NOT NULL,
    "credentialType" TEXT NOT NULL,
    "title" TEXT NOT NULL,
    "issuer" TEXT NOT NULL DEFAULT 'MoniGrot Autonomous Protocol',
    "signatureHash" TEXT NOT NULL,
    "metadata" TEXT NOT NULL,
    "revoked" BOOLEAN NOT NULL DEFAULT false,
    "issuedAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "expiresAt" TIMESTAMP(3),

    CONSTRAINT "AttestationCredential_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "BusinessEconomics" (
    "id" TEXT NOT NULL,
    "userId" TEXT NOT NULL,
    "grossMargin" DOUBLE PRECISION NOT NULL DEFAULT 0.5,
    "averageOrderValue" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "targetCac" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "customerLtv" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "emailListSize" INTEGER NOT NULL DEFAULT 0,
    "monthlyVisitors" INTEGER NOT NULL DEFAULT 0,
    "socialFollowers" TEXT NOT NULL DEFAULT '{}',
    "primaryBottleneck" TEXT NOT NULL DEFAULT 'awareness',
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "BusinessEconomics_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "AutonomySettings" (
    "id" TEXT NOT NULL,
    "userId" TEXT NOT NULL,
    "autonomyLevel" INTEGER NOT NULL DEFAULT 80,
    "approvalThresholdAmount" DOUBLE PRECISION NOT NULL DEFAULT 100000,
    "requireCreativeApproval" BOOLEAN NOT NULL DEFAULT true,
    "requireAdSpendApproval" BOOLEAN NOT NULL DEFAULT true,
    "requireCopyApproval" BOOLEAN NOT NULL DEFAULT false,
    "requireDistributorApproval" BOOLEAN NOT NULL DEFAULT false,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "AutonomySettings_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "MarketingProject" (
    "id" TEXT NOT NULL,
    "userId" TEXT NOT NULL,
    "title" TEXT NOT NULL,
    "objectiveType" TEXT NOT NULL,
    "targetRevenue" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "targetCount" INTEGER NOT NULL DEFAULT 0,
    "targetUnit" TEXT NOT NULL DEFAULT 'customers',
    "budgetTotal" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "budgetCurrency" TEXT NOT NULL DEFAULT 'NGN',
    "deadline" TIMESTAMP(3) NOT NULL,
    "status" TEXT NOT NULL DEFAULT 'active',
    "currentStage" TEXT NOT NULL DEFAULT 'STRATEGIZE',
    "strategyPlan" TEXT NOT NULL,
    "teamRoster" TEXT NOT NULL,
    "cacCeiling" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "actualCac" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "budgetSpent" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "acquiredCount" INTEGER NOT NULL DEFAULT 0,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "MarketingProject_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "WorkforceTalent" (
    "id" TEXT NOT NULL,
    "name" TEXT NOT NULL,
    "email" TEXT NOT NULL,
    "avatarUrl" TEXT,
    "role" TEXT NOT NULL,
    "bio" TEXT,
    "capabilityScores" TEXT NOT NULL,
    "reliabilityScore" DOUBLE PRECISION NOT NULL DEFAULT 95.0,
    "conversionRating" DOUBLE PRECISION NOT NULL DEFAULT 88.0,
    "completedGigs" INTEGER NOT NULL DEFAULT 0,
    "languages" TEXT NOT NULL DEFAULT 'English',
    "location" TEXT NOT NULL DEFAULT 'Lagos, Nigeria',
    "dailyRate" DOUBLE PRECISION NOT NULL DEFAULT 15000,
    "availability" TEXT NOT NULL DEFAULT 'available',
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "WorkforceTalent_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "WorkOrderGig" (
    "id" TEXT NOT NULL,
    "projectId" TEXT NOT NULL,
    "userId" TEXT NOT NULL,
    "title" TEXT NOT NULL,
    "deliverableType" TEXT NOT NULL,
    "roleNeeded" TEXT NOT NULL,
    "brief" TEXT NOT NULL,
    "budget" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "deadline" TIMESTAMP(3) NOT NULL,
    "assignedTalentId" TEXT,
    "status" TEXT NOT NULL DEFAULT 'open',
    "deliverableUrl" TEXT,
    "aiQualityAudit" TEXT,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "WorkOrderGig_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "ApprovalGate" (
    "id" TEXT NOT NULL,
    "projectId" TEXT NOT NULL,
    "userId" TEXT NOT NULL,
    "title" TEXT NOT NULL,
    "actionType" TEXT NOT NULL,
    "description" TEXT NOT NULL,
    "costAmount" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "riskLevel" TEXT NOT NULL DEFAULT 'medium',
    "status" TEXT NOT NULL DEFAULT 'pending_merchant',
    "reviewedAt" TIMESTAMP(3),
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "ApprovalGate_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "CampaignBounty" (
    "id" TEXT NOT NULL,
    "userId" TEXT NOT NULL,
    "title" TEXT NOT NULL,
    "category" TEXT NOT NULL,
    "payoutType" TEXT NOT NULL,
    "payoutAmount" DOUBLE PRECISION NOT NULL,
    "isPercentage" BOOLEAN NOT NULL DEFAULT false,
    "productPrice" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "escrowTotal" DOUBLE PRECISION NOT NULL,
    "escrowRemaining" DOUBLE PRECISION NOT NULL,
    "targetAudience" TEXT NOT NULL,
    "destinationUrl" TEXT NOT NULL,
    "requirements" TEXT,
    "status" TEXT NOT NULL DEFAULT 'active',
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "CampaignBounty_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "BountyClaim" (
    "id" TEXT NOT NULL,
    "bountyId" TEXT NOT NULL,
    "marketerId" TEXT NOT NULL,
    "trackingCode" TEXT NOT NULL,
    "shortLink" TEXT,
    "clicksCount" INTEGER NOT NULL DEFAULT 0,
    "status" TEXT NOT NULL DEFAULT 'active',
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "BountyClaim_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "BountyConversion" (
    "id" TEXT NOT NULL,
    "bountyId" TEXT NOT NULL,
    "claimId" TEXT NOT NULL,
    "customerIdentifier" TEXT NOT NULL,
    "saleAmount" DOUBLE PRECISION NOT NULL,
    "payoutAmount" DOUBLE PRECISION NOT NULL,
    "platformFee" DOUBLE PRECISION NOT NULL,
    "verificationMethod" TEXT NOT NULL,
    "status" TEXT NOT NULL DEFAULT 'pending_escrow',
    "autoReleaseAt" TIMESTAMP(3),
    "proofHash" TEXT,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "releasedAt" TIMESTAMP(3),

    CONSTRAINT "BountyConversion_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "DistributorWallet" (
    "id" TEXT NOT NULL,
    "userId" TEXT NOT NULL,
    "pendingBalance" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "clearedBalance" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "totalWithdrawn" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "bankName" TEXT,
    "accountNumber" TEXT,
    "accountName" TEXT,
    "cryptoWalletAddress" TEXT,
    "cryptoNetwork" TEXT DEFAULT 'base',
    "preferredPayoutMethod" TEXT DEFAULT 'bank',
    "usdcBalance" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "totalWithdrawnUsdc" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "DistributorWallet_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "EdgeNodeConfig" (
    "id" TEXT NOT NULL,
    "userId" TEXT NOT NULL,
    "nodeName" TEXT NOT NULL DEFAULT 'Sovereign Edge Node',
    "nodeMode" TEXT NOT NULL DEFAULT 'sovereign_edge',
    "localLlmEndpoint" TEXT NOT NULL DEFAULT 'http://localhost:11434',
    "localModelName" TEXT NOT NULL DEFAULT 'llama3.2:latest',
    "status" TEXT NOT NULL DEFAULT 'online',
    "anonymizeData" BOOLEAN NOT NULL DEFAULT true,
    "differentialPrivacyEpsilon" DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    "federationOptIn" BOOLEAN NOT NULL DEFAULT true,
    "lastHeartbeatAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "EdgeNodeConfig_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "FederatedGradientSubmission" (
    "id" TEXT NOT NULL,
    "nodeId" TEXT NOT NULL,
    "userId" TEXT NOT NULL,
    "businessCategory" TEXT NOT NULL,
    "timeWindow" TEXT NOT NULL,
    "gradientVector" TEXT NOT NULL,
    "sampleWeight" DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    "privacyEpsilon" DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    "merkleRoot" TEXT NOT NULL,
    "status" TEXT NOT NULL DEFAULT 'pending_epoch',
    "submittedAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "FederatedGradientSubmission_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "FederatedGlobalWeightMatrix" (
    "id" TEXT NOT NULL,
    "businessCategory" TEXT NOT NULL,
    "epochIndex" INTEGER NOT NULL DEFAULT 1,
    "totalContributingNodes" INTEGER NOT NULL DEFAULT 0,
    "totalAggregatedSamples" INTEGER NOT NULL DEFAULT 0,
    "weightsJson" TEXT NOT NULL,
    "consensusHash" TEXT NOT NULL,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "FederatedGlobalWeightMatrix_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "SovereignSmtpConfig" (
    "id" TEXT NOT NULL,
    "userId" TEXT NOT NULL,
    "provider" TEXT NOT NULL DEFAULT 'custom',
    "host" TEXT NOT NULL,
    "port" INTEGER NOT NULL DEFAULT 587,
    "username" TEXT NOT NULL,
    "passwordEncrypted" TEXT NOT NULL,
    "useTls" BOOLEAN NOT NULL DEFAULT true,
    "senderName" TEXT NOT NULL,
    "senderEmail" TEXT NOT NULL,
    "replyToEmail" TEXT,
    "isVerified" BOOLEAN NOT NULL DEFAULT false,
    "lastTestedAt" TIMESTAMP(3),
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "SovereignSmtpConfig_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "SovereignDataBackup" (
    "id" TEXT NOT NULL,
    "userId" TEXT NOT NULL,
    "bundleType" TEXT NOT NULL DEFAULT 'growth_dna_complete',
    "fileSize" INTEGER NOT NULL DEFAULT 0,
    "recordsCount" INTEGER NOT NULL DEFAULT 0,
    "merkleChecksum" TEXT NOT NULL,
    "format" TEXT NOT NULL DEFAULT 'json',
    "status" TEXT NOT NULL DEFAULT 'ready',
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "SovereignDataBackup_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "AdPlatformConnection" (
    "id" TEXT NOT NULL,
    "userId" TEXT NOT NULL,
    "platform" TEXT NOT NULL,
    "accessToken" TEXT NOT NULL,
    "refreshToken" TEXT,
    "adAccountId" TEXT NOT NULL,
    "adAccountName" TEXT,
    "expiresAt" TIMESTAMP(3),
    "status" TEXT NOT NULL DEFAULT 'active',
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "AdPlatformConnection_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "AdDeploymentLog" (
    "id" TEXT NOT NULL,
    "projectId" TEXT NOT NULL,
    "userId" TEXT NOT NULL,
    "platform" TEXT NOT NULL,
    "platformCampaignId" TEXT,
    "platformAdSetId" TEXT,
    "platformAdId" TEXT,
    "campaignName" TEXT,
    "dailyBudget" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "targetCac" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "status" TEXT NOT NULL DEFAULT 'deploying',
    "liveCpa" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "liveRoas" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "liveImpressions" INTEGER NOT NULL DEFAULT 0,
    "liveClicks" INTEGER NOT NULL DEFAULT 0,
    "liveSpend" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "lastSyncedAt" TIMESTAMP(3),
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "AdDeploymentLog_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "StoreConnection" (
    "id" TEXT NOT NULL,
    "userId" TEXT NOT NULL,
    "platform" TEXT NOT NULL,
    "storeName" TEXT,
    "storeUrl" TEXT,
    "accessToken" TEXT NOT NULL,
    "webhookSecret" TEXT,
    "productCount" INTEGER NOT NULL DEFAULT 0,
    "orderCount" INTEGER NOT NULL DEFAULT 0,
    "customerCount" INTEGER NOT NULL DEFAULT 0,
    "mrr" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "totalRevenue" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "churnRatePct" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "avgOrderValue" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "status" TEXT NOT NULL DEFAULT 'active',
    "lastSyncedAt" TIMESTAMP(3),
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "StoreConnection_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "StoreProduct" (
    "id" TEXT NOT NULL,
    "userId" TEXT NOT NULL,
    "platform" TEXT NOT NULL,
    "externalId" TEXT,
    "title" TEXT NOT NULL,
    "sku" TEXT,
    "price" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "currency" TEXT NOT NULL DEFAULT 'NGN',
    "imageUrl" TEXT,
    "inventoryCount" INTEGER NOT NULL DEFAULT 0,
    "status" TEXT NOT NULL DEFAULT 'active',
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "StoreProduct_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "WhatsAppAccount" (
    "id" TEXT NOT NULL,
    "userId" TEXT NOT NULL,
    "phoneNumberId" TEXT NOT NULL,
    "wabaId" TEXT,
    "displayPhoneNumber" TEXT NOT NULL,
    "accessToken" TEXT NOT NULL,
    "webhookVerifyToken" TEXT NOT NULL DEFAULT 'monigrot_wa_verify_secret',
    "aiAutoPilot" BOOLEAN NOT NULL DEFAULT true,
    "status" TEXT NOT NULL DEFAULT 'active',
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "WhatsAppAccount_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "WhatsAppMessage" (
    "id" TEXT NOT NULL,
    "userId" TEXT NOT NULL,
    "leadId" TEXT,
    "customerPhone" TEXT NOT NULL,
    "customerName" TEXT,
    "direction" TEXT NOT NULL,
    "messageType" TEXT NOT NULL DEFAULT 'text',
    "body" TEXT NOT NULL,
    "whatsappMessageId" TEXT,
    "status" TEXT NOT NULL DEFAULT 'sent',
    "senderType" TEXT NOT NULL DEFAULT 'human',
    "senderName" TEXT,
    "metadata" TEXT,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "WhatsAppMessage_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "AttributionPixelConfig" (
    "id" TEXT NOT NULL,
    "userId" TEXT NOT NULL,
    "pixelId" TEXT NOT NULL,
    "siteDomain" TEXT,
    "metaPixelId" TEXT,
    "metaCapiToken" TEXT,
    "googleMeasurementId" TEXT,
    "googleApiSecret" TEXT,
    "tiktokPixelId" TEXT,
    "tiktokAccessToken" TEXT,
    "enableCapi" BOOLEAN NOT NULL DEFAULT true,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "AttributionPixelConfig_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "VisitorTouchpoint" (
    "id" TEXT NOT NULL,
    "userId" TEXT NOT NULL,
    "visitorId" TEXT NOT NULL,
    "sessionId" TEXT,
    "eventType" TEXT NOT NULL DEFAULT 'PageView',
    "channel" TEXT NOT NULL,
    "source" TEXT,
    "medium" TEXT,
    "campaign" TEXT,
    "content" TEXT,
    "landingUrl" TEXT,
    "referrer" TEXT,
    "clickId" TEXT,
    "ipAddress" TEXT,
    "userAgent" TEXT,
    "customerEmail" TEXT,
    "customerPhone" TEXT,
    "metadata" TEXT,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "VisitorTouchpoint_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "AttributionConversion" (
    "id" TEXT NOT NULL,
    "userId" TEXT NOT NULL,
    "visitorId" TEXT NOT NULL,
    "orderId" TEXT NOT NULL,
    "saleAmount" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "currency" TEXT NOT NULL DEFAULT 'NGN',
    "cogsAmount" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "adSpendAttributed" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "bountyPaid" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "deliveryFee" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "netProfit" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "paymentMethod" TEXT NOT NULL DEFAULT 'paystack',
    "deliveryStatus" TEXT NOT NULL DEFAULT 'pending',
    "deliveryOtp" TEXT,
    "deliveryOtpVerifiedAt" TIMESTAMP(3),
    "customerEmail" TEXT,
    "customerPhone" TEXT,
    "customerName" TEXT,
    "touchpointsCount" INTEGER NOT NULL DEFAULT 1,
    "journeySummary" TEXT,
    "firstTouchChannel" TEXT,
    "lastTouchChannel" TEXT,
    "capiStatus" TEXT NOT NULL DEFAULT 'pending',
    "capiPayload" TEXT,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "AttributionConversion_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "Workspace" (
    "id" TEXT NOT NULL,
    "name" TEXT NOT NULL,
    "slug" TEXT NOT NULL,
    "category" TEXT DEFAULT 'E-Commerce',
    "targetAudience" TEXT,
    "brandTone" TEXT DEFAULT 'Authoritative & Data-Driven',
    "primaryColor" TEXT DEFAULT '#2563eb',
    "currency" TEXT NOT NULL DEFAULT 'NGN',
    "ownerId" TEXT NOT NULL,
    "monthlyAdSpendCap" DOUBLE PRECISION DEFAULT 1000000,
    "emergencyStopThreshold" DOUBLE PRECISION DEFAULT 500000,
    "timezone" TEXT DEFAULT 'Africa/Lagos',
    "whatsappSenderPhone" TEXT,
    "bizitfloTrustLevel" INTEGER DEFAULT 5,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "Workspace_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "WorkspaceMember" (
    "id" TEXT NOT NULL,
    "workspaceId" TEXT NOT NULL,
    "userId" TEXT NOT NULL,
    "role" TEXT NOT NULL DEFAULT 'admin',
    "spendLimit" DOUBLE PRECISION NOT NULL DEFAULT 50000,
    "status" TEXT NOT NULL DEFAULT 'active',
    "invitedEmail" TEXT,
    "inviteToken" TEXT,
    "inviteExpiresAt" TIMESTAMP(3),
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "WorkspaceMember_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "WorkspaceApprovalRequest" (
    "id" TEXT NOT NULL,
    "workspaceId" TEXT NOT NULL,
    "requesterId" TEXT NOT NULL,
    "title" TEXT NOT NULL,
    "actionType" TEXT NOT NULL,
    "proposedAmount" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "currency" TEXT NOT NULL DEFAULT 'NGN',
    "status" TEXT NOT NULL DEFAULT 'pending',
    "decisionNotes" TEXT,
    "reviewedAt" TIMESTAMP(3),
    "approvalToken" TEXT NOT NULL,
    "whatsappAlertSent" BOOLEAN NOT NULL DEFAULT false,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "WorkspaceApprovalRequest_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "MarketingChannelConnection" (
    "id" TEXT NOT NULL,
    "workspaceId" TEXT NOT NULL,
    "platform" TEXT NOT NULL,
    "platformLabel" TEXT NOT NULL,
    "accountName" TEXT NOT NULL,
    "accountId" TEXT,
    "status" TEXT NOT NULL DEFAULT 'connected',
    "bestTimeWindows" TEXT,
    "audienceSize" INTEGER NOT NULL DEFAULT 0,
    "engagementRate" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "webhookUrl" TEXT,
    "apiKeyMasked" TEXT,
    "apiSecret" TEXT,
    "configJson" TEXT,
    "lastDispatchedAt" TIMESTAMP(3),
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "MarketingChannelConnection_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "ScheduledMarketingPost" (
    "id" TEXT NOT NULL,
    "workspaceId" TEXT NOT NULL,
    "creatorId" TEXT NOT NULL,
    "title" TEXT NOT NULL,
    "caption" TEXT NOT NULL,
    "mediaUrls" TEXT,
    "platforms" TEXT NOT NULL,
    "scheduledFor" TIMESTAMP(3) NOT NULL,
    "publishedAt" TIMESTAMP(3),
    "status" TEXT NOT NULL DEFAULT 'scheduled',
    "dispatchSummary" TEXT,
    "aiRecommendedTime" BOOLEAN NOT NULL DEFAULT false,
    "aiFormatType" TEXT,
    "aiConfidenceScore" DOUBLE PRECISION DEFAULT 0.92,
    "utmCampaign" TEXT,
    "attributedImpressions" INTEGER NOT NULL DEFAULT 0,
    "attributedClicks" INTEGER NOT NULL DEFAULT 0,
    "attributedConversions" INTEGER NOT NULL DEFAULT 0,
    "attributedRevenue" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "ScheduledMarketingPost_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "ScheduledMarketingPostChannel" (
    "id" TEXT NOT NULL,
    "postId" TEXT NOT NULL,
    "channelId" TEXT NOT NULL,
    "status" TEXT NOT NULL DEFAULT 'pending',
    "externalPostUrl" TEXT,
    "errorMessage" TEXT,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "ScheduledMarketingPostChannel_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "MarketingContentRecommendation" (
    "id" TEXT NOT NULL,
    "workspaceId" TEXT NOT NULL,
    "topic" TEXT NOT NULL,
    "targetNiche" TEXT NOT NULL,
    "recommendedPlatforms" TEXT NOT NULL,
    "suggestedHook" TEXT NOT NULL,
    "captionDraft" TEXT NOT NULL,
    "recommendedPostTime" TIMESTAMP(3) NOT NULL,
    "reasoning" TEXT NOT NULL,
    "expectedRoasLift" DOUBLE PRECISION NOT NULL DEFAULT 1.4,
    "status" TEXT NOT NULL DEFAULT 'pending',
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "MarketingContentRecommendation_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "StorefrontPromoBanner" (
    "id" TEXT NOT NULL,
    "workspaceId" TEXT NOT NULL,
    "title" TEXT NOT NULL,
    "promoCode" TEXT,
    "bannerText" TEXT NOT NULL,
    "actionUrl" TEXT,
    "buttonText" TEXT DEFAULT 'Shop Now',
    "backgroundColor" TEXT DEFAULT '#0f172a',
    "textColor" TEXT DEFAULT '#ffffff',
    "accentColor" TEXT DEFAULT '#22c55e',
    "isActive" BOOLEAN NOT NULL DEFAULT true,
    "expiresAt" TIMESTAMP(3),
    "impressions" INTEGER NOT NULL DEFAULT 0,
    "clicks" INTEGER NOT NULL DEFAULT 0,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "StorefrontPromoBanner_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "MediaAsset" (
    "id" TEXT NOT NULL,
    "userId" TEXT NOT NULL,
    "kind" TEXT NOT NULL,
    "source" TEXT NOT NULL,
    "url" TEXT NOT NULL,
    "thumbUrl" TEXT,
    "storageKey" TEXT NOT NULL,
    "mimeType" TEXT NOT NULL,
    "width" INTEGER,
    "height" INTEGER,
    "durationSec" DOUBLE PRECISION,
    "prompt" TEXT,
    "meta" TEXT,
    "creditsUsed" INTEGER NOT NULL DEFAULT 0,
    "utmCampaign" TEXT,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "MediaAsset_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "MediaJob" (
    "id" TEXT NOT NULL,
    "userId" TEXT NOT NULL,
    "type" TEXT NOT NULL,
    "status" TEXT NOT NULL DEFAULT 'queued',
    "provider" TEXT,
    "providerJobId" TEXT,
    "statusUrl" TEXT,
    "responseUrl" TEXT,
    "prompt" TEXT,
    "params" TEXT,
    "assetId" TEXT,
    "error" TEXT,
    "creditsReserved" INTEGER NOT NULL DEFAULT 0,
    "creditsRefunded" BOOLEAN NOT NULL DEFAULT false,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "MediaJob_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "CreditAccount" (
    "userId" TEXT NOT NULL,
    "trialBalance" INTEGER NOT NULL DEFAULT 0,
    "trialEndsAt" TIMESTAMP(3) NOT NULL,
    "paidBalance" INTEGER NOT NULL DEFAULT 0,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "CreditAccount_pkey" PRIMARY KEY ("userId")
);

-- CreateTable
CREATE TABLE "CreditLedger" (
    "id" TEXT NOT NULL,
    "userId" TEXT NOT NULL,
    "delta" INTEGER NOT NULL,
    "reason" TEXT NOT NULL,
    "refId" TEXT,
    "balanceAfter" INTEGER NOT NULL,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "CreditLedger_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "ExecutiveSession" (
    "id" TEXT NOT NULL,
    "userId" TEXT NOT NULL,
    "workspaceId" TEXT,
    "kind" TEXT NOT NULL DEFAULT 'boardroom',
    "trigger" TEXT NOT NULL DEFAULT 'manual',
    "topic" TEXT NOT NULL,
    "status" TEXT NOT NULL DEFAULT 'running',
    "leadAgentId" TEXT,
    "snapshot" JSONB,
    "resolution" JSONB,
    "consensusPct" INTEGER,
    "consensusLabel" TEXT,
    "requiresApproval" BOOLEAN NOT NULL DEFAULT false,
    "error" TEXT,
    "inputTokens" INTEGER NOT NULL DEFAULT 0,
    "cachedInputTokens" INTEGER NOT NULL DEFAULT 0,
    "outputTokens" INTEGER NOT NULL DEFAULT 0,
    "creditsCharged" INTEGER NOT NULL DEFAULT 0,
    "durationMs" INTEGER,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "completedAt" TIMESTAMP(3),

    CONSTRAINT "ExecutiveSession_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "ExecutiveTurn" (
    "id" TEXT NOT NULL,
    "sessionId" TEXT NOT NULL,
    "agentId" TEXT NOT NULL,
    "round" INTEGER NOT NULL,
    "stance" TEXT NOT NULL,
    "confidence" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "relevance" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "headline" TEXT NOT NULL,
    "content" JSONB NOT NULL,
    "model" TEXT,
    "inputTokens" INTEGER NOT NULL DEFAULT 0,
    "cachedInputTokens" INTEGER NOT NULL DEFAULT 0,
    "outputTokens" INTEGER NOT NULL DEFAULT 0,
    "toolCalls" INTEGER NOT NULL DEFAULT 0,
    "latencyMs" INTEGER NOT NULL DEFAULT 0,
    "error" TEXT,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "ExecutiveTurn_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "ExecutiveActionItem" (
    "id" TEXT NOT NULL,
    "sessionId" TEXT NOT NULL,
    "userId" TEXT NOT NULL,
    "ownerAgentId" TEXT NOT NULL,
    "type" TEXT NOT NULL,
    "title" TEXT NOT NULL,
    "rationale" TEXT NOT NULL,
    "payload" JSONB NOT NULL,
    "priority" TEXT NOT NULL DEFAULT 'medium',
    "kpi" TEXT,
    "estimatedCost" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "riskLevel" TEXT NOT NULL DEFAULT 'low',
    "dueAt" TIMESTAMP(3),
    "status" TEXT NOT NULL DEFAULT 'proposed',
    "requiresApproval" BOOLEAN NOT NULL DEFAULT true,
    "policyReason" TEXT,
    "decidedBy" TEXT,
    "decidedAt" TIMESTAMP(3),
    "executedAt" TIMESTAMP(3),
    "result" JSONB,
    "error" TEXT,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "ExecutiveActionItem_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "ExecutiveAgentConfig" (
    "agentId" TEXT NOT NULL,
    "enabled" BOOLEAN NOT NULL DEFAULT true,
    "model" TEXT,
    "temperature" DOUBLE PRECISION,
    "promptAddendum" TEXT,
    "votingWeight" DOUBLE PRECISION NOT NULL DEFAULT 1,
    "updatedBy" TEXT,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "ExecutiveAgentConfig_pkey" PRIMARY KEY ("agentId")
);

-- CreateTable
CREATE TABLE "ExecutiveAutopilot" (
    "userId" TEXT NOT NULL,
    "enabled" BOOLEAN NOT NULL DEFAULT false,
    "cadenceHours" INTEGER NOT NULL DEFAULT 24,
    "maxActionsPerCycle" INTEGER NOT NULL DEFAULT 5,
    "focus" TEXT,
    "nextRunAt" TIMESTAMP(3),
    "lastRunAt" TIMESTAMP(3),
    "lastSessionId" TEXT,
    "leaseUntil" TIMESTAMP(3),
    "consecutiveFailures" INTEGER NOT NULL DEFAULT 0,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "ExecutiveAutopilot_pkey" PRIMARY KEY ("userId")
);

-- CreateTable
CREATE TABLE "ExecutiveEvent" (
    "id" TEXT NOT NULL,
    "sessionId" TEXT NOT NULL,
    "seq" INTEGER NOT NULL,
    "type" TEXT NOT NULL,
    "payload" JSONB NOT NULL,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "ExecutiveEvent_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "ExecutiveOutcomeReview" (
    "id" TEXT NOT NULL,
    "sessionId" TEXT NOT NULL,
    "userId" TEXT NOT NULL,
    "metricKey" TEXT NOT NULL,
    "metricLabel" TEXT NOT NULL,
    "direction" TEXT NOT NULL,
    "baselineValue" DOUBLE PRECISION,
    "targetValue" DOUBLE PRECISION,
    "observedValue" DOUBLE PRECISION,
    "reviewAt" TIMESTAMP(3) NOT NULL,
    "status" TEXT NOT NULL DEFAULT 'pending',
    "evaluatedAt" TIMESTAMP(3),
    "note" TEXT,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "ExecutiveOutcomeReview_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "ExecutiveTenantLimit" (
    "userId" TEXT NOT NULL,
    "monthlyTokenBudget" INTEGER,
    "updatedBy" TEXT,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "ExecutiveTenantLimit_pkey" PRIMARY KEY ("userId")
);

-- CreateIndex
CREATE UNIQUE INDEX "User_email_key" ON "User"("email");

-- CreateIndex
CREATE UNIQUE INDEX "CampaignMetric_campaignId_date_key" ON "CampaignMetric"("campaignId", "date");

-- CreateIndex
CREATE UNIQUE INDEX "CommunityProfile_userId_key" ON "CommunityProfile"("userId");

-- CreateIndex
CREATE UNIQUE INDEX "SequenceStep_sequenceId_stepOrder_key" ON "SequenceStep"("sequenceId", "stepOrder");

-- CreateIndex
CREATE UNIQUE INDEX "SequenceEnrollment_sequenceId_leadId_key" ON "SequenceEnrollment"("sequenceId", "leadId");

-- CreateIndex
CREATE UNIQUE INDEX "AffiliatePartner_code_key" ON "AffiliatePartner"("code");

-- CreateIndex
CREATE UNIQUE INDEX "ChannelPerformanceBenchmark_businessCategory_channelType_re_key" ON "ChannelPerformanceBenchmark"("businessCategory", "channelType", "region");

-- CreateIndex
CREATE UNIQUE INDEX "NetworkMarketer_email_key" ON "NetworkMarketer"("email");

-- CreateIndex
CREATE UNIQUE INDEX "CrossBusinessPartnership_referralCode_key" ON "CrossBusinessPartnership"("referralCode");

-- CreateIndex
CREATE UNIQUE INDEX "DistributionSyndicate_slug_key" ON "DistributionSyndicate"("slug");

-- CreateIndex
CREATE UNIQUE INDEX "SyndicateMember_syndicateId_userId_key" ON "SyndicateMember"("syndicateId", "userId");

-- CreateIndex
CREATE UNIQUE INDEX "SyndicateBountyClaim_trackingCode_key" ON "SyndicateBountyClaim"("trackingCode");

-- CreateIndex
CREATE UNIQUE INDEX "ContributorReputation_userId_key" ON "ContributorReputation"("userId");

-- CreateIndex
CREATE UNIQUE INDEX "AttestationCredential_signatureHash_key" ON "AttestationCredential"("signatureHash");

-- CreateIndex
CREATE UNIQUE INDEX "BusinessEconomics_userId_key" ON "BusinessEconomics"("userId");

-- CreateIndex
CREATE UNIQUE INDEX "AutonomySettings_userId_key" ON "AutonomySettings"("userId");

-- CreateIndex
CREATE UNIQUE INDEX "WorkforceTalent_email_key" ON "WorkforceTalent"("email");

-- CreateIndex
CREATE UNIQUE INDEX "BountyClaim_trackingCode_key" ON "BountyClaim"("trackingCode");

-- CreateIndex
CREATE UNIQUE INDEX "DistributorWallet_userId_key" ON "DistributorWallet"("userId");

-- CreateIndex
CREATE UNIQUE INDEX "EdgeNodeConfig_userId_key" ON "EdgeNodeConfig"("userId");

-- CreateIndex
CREATE UNIQUE INDEX "FederatedGlobalWeightMatrix_businessCategory_key" ON "FederatedGlobalWeightMatrix"("businessCategory");

-- CreateIndex
CREATE UNIQUE INDEX "SovereignSmtpConfig_userId_key" ON "SovereignSmtpConfig"("userId");

-- CreateIndex
CREATE UNIQUE INDEX "AdPlatformConnection_userId_platform_key" ON "AdPlatformConnection"("userId", "platform");

-- CreateIndex
CREATE UNIQUE INDEX "StoreConnection_userId_platform_key" ON "StoreConnection"("userId", "platform");

-- CreateIndex
CREATE INDEX "StoreProduct_userId_platform_idx" ON "StoreProduct"("userId", "platform");

-- CreateIndex
CREATE UNIQUE INDEX "WhatsAppAccount_userId_key" ON "WhatsAppAccount"("userId");

-- CreateIndex
CREATE INDEX "WhatsAppMessage_userId_customerPhone_idx" ON "WhatsAppMessage"("userId", "customerPhone");

-- CreateIndex
CREATE INDEX "WhatsAppMessage_leadId_idx" ON "WhatsAppMessage"("leadId");

-- CreateIndex
CREATE UNIQUE INDEX "AttributionPixelConfig_userId_key" ON "AttributionPixelConfig"("userId");

-- CreateIndex
CREATE UNIQUE INDEX "AttributionPixelConfig_pixelId_key" ON "AttributionPixelConfig"("pixelId");

-- CreateIndex
CREATE INDEX "VisitorTouchpoint_userId_visitorId_idx" ON "VisitorTouchpoint"("userId", "visitorId");

-- CreateIndex
CREATE INDEX "VisitorTouchpoint_userId_channel_idx" ON "VisitorTouchpoint"("userId", "channel");

-- CreateIndex
CREATE INDEX "VisitorTouchpoint_userId_customerPhone_idx" ON "VisitorTouchpoint"("userId", "customerPhone");

-- CreateIndex
CREATE INDEX "AttributionConversion_userId_orderId_idx" ON "AttributionConversion"("userId", "orderId");

-- CreateIndex
CREATE INDEX "AttributionConversion_userId_visitorId_idx" ON "AttributionConversion"("userId", "visitorId");

-- CreateIndex
CREATE INDEX "AttributionConversion_userId_deliveryStatus_idx" ON "AttributionConversion"("userId", "deliveryStatus");

-- CreateIndex
CREATE UNIQUE INDEX "Workspace_slug_key" ON "Workspace"("slug");

-- CreateIndex
CREATE INDEX "Workspace_ownerId_idx" ON "Workspace"("ownerId");

-- CreateIndex
CREATE UNIQUE INDEX "WorkspaceMember_inviteToken_key" ON "WorkspaceMember"("inviteToken");

-- CreateIndex
CREATE INDEX "WorkspaceMember_workspaceId_idx" ON "WorkspaceMember"("workspaceId");

-- CreateIndex
CREATE INDEX "WorkspaceMember_userId_idx" ON "WorkspaceMember"("userId");

-- CreateIndex
CREATE UNIQUE INDEX "WorkspaceMember_workspaceId_userId_key" ON "WorkspaceMember"("workspaceId", "userId");

-- CreateIndex
CREATE UNIQUE INDEX "WorkspaceApprovalRequest_approvalToken_key" ON "WorkspaceApprovalRequest"("approvalToken");

-- CreateIndex
CREATE INDEX "WorkspaceApprovalRequest_workspaceId_idx" ON "WorkspaceApprovalRequest"("workspaceId");

-- CreateIndex
CREATE INDEX "WorkspaceApprovalRequest_status_idx" ON "WorkspaceApprovalRequest"("status");

-- CreateIndex
CREATE INDEX "MarketingChannelConnection_workspaceId_idx" ON "MarketingChannelConnection"("workspaceId");

-- CreateIndex
CREATE UNIQUE INDEX "MarketingChannelConnection_workspaceId_platform_accountName_key" ON "MarketingChannelConnection"("workspaceId", "platform", "accountName");

-- CreateIndex
CREATE INDEX "ScheduledMarketingPost_workspaceId_idx" ON "ScheduledMarketingPost"("workspaceId");

-- CreateIndex
CREATE INDEX "ScheduledMarketingPost_status_idx" ON "ScheduledMarketingPost"("status");

-- CreateIndex
CREATE INDEX "ScheduledMarketingPost_scheduledFor_idx" ON "ScheduledMarketingPost"("scheduledFor");

-- CreateIndex
CREATE UNIQUE INDEX "ScheduledMarketingPostChannel_postId_channelId_key" ON "ScheduledMarketingPostChannel"("postId", "channelId");

-- CreateIndex
CREATE INDEX "MarketingContentRecommendation_workspaceId_idx" ON "MarketingContentRecommendation"("workspaceId");

-- CreateIndex
CREATE INDEX "MarketingContentRecommendation_status_idx" ON "MarketingContentRecommendation"("status");

-- CreateIndex
CREATE INDEX "StorefrontPromoBanner_workspaceId_idx" ON "StorefrontPromoBanner"("workspaceId");

-- CreateIndex
CREATE INDEX "StorefrontPromoBanner_isActive_idx" ON "StorefrontPromoBanner"("isActive");

-- CreateIndex
CREATE INDEX "MediaAsset_userId_createdAt_idx" ON "MediaAsset"("userId", "createdAt");

-- CreateIndex
CREATE INDEX "MediaJob_status_updatedAt_idx" ON "MediaJob"("status", "updatedAt");

-- CreateIndex
CREATE INDEX "MediaJob_userId_createdAt_idx" ON "MediaJob"("userId", "createdAt");

-- CreateIndex
CREATE INDEX "CreditLedger_userId_createdAt_idx" ON "CreditLedger"("userId", "createdAt");

-- CreateIndex
CREATE UNIQUE INDEX "CreditLedger_reason_refId_key" ON "CreditLedger"("reason", "refId");

-- CreateIndex
CREATE INDEX "ExecutiveSession_userId_createdAt_idx" ON "ExecutiveSession"("userId", "createdAt");

-- CreateIndex
CREATE INDEX "ExecutiveSession_status_createdAt_idx" ON "ExecutiveSession"("status", "createdAt");

-- CreateIndex
CREATE INDEX "ExecutiveSession_kind_createdAt_idx" ON "ExecutiveSession"("kind", "createdAt");

-- CreateIndex
CREATE UNIQUE INDEX "ExecutiveTurn_sessionId_agentId_round_key" ON "ExecutiveTurn"("sessionId", "agentId", "round");

-- CreateIndex
CREATE INDEX "ExecutiveActionItem_userId_status_idx" ON "ExecutiveActionItem"("userId", "status");

-- CreateIndex
CREATE INDEX "ExecutiveActionItem_sessionId_idx" ON "ExecutiveActionItem"("sessionId");

-- CreateIndex
CREATE INDEX "ExecutiveAutopilot_enabled_nextRunAt_idx" ON "ExecutiveAutopilot"("enabled", "nextRunAt");

-- CreateIndex
CREATE UNIQUE INDEX "ExecutiveEvent_sessionId_seq_key" ON "ExecutiveEvent"("sessionId", "seq");

-- CreateIndex
CREATE INDEX "ExecutiveOutcomeReview_status_reviewAt_idx" ON "ExecutiveOutcomeReview"("status", "reviewAt");

-- CreateIndex
CREATE INDEX "ExecutiveOutcomeReview_userId_createdAt_idx" ON "ExecutiveOutcomeReview"("userId", "createdAt");

-- AddForeignKey
ALTER TABLE "Lead" ADD CONSTRAINT "Lead_workspaceId_fkey" FOREIGN KEY ("workspaceId") REFERENCES "Workspace"("id") ON DELETE SET NULL ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "Lead" ADD CONSTRAINT "Lead_assigneeId_fkey" FOREIGN KEY ("assigneeId") REFERENCES "User"("id") ON DELETE SET NULL ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "Task" ADD CONSTRAINT "Task_leadId_fkey" FOREIGN KEY ("leadId") REFERENCES "Lead"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "Task" ADD CONSTRAINT "Task_assigneeId_fkey" FOREIGN KEY ("assigneeId") REFERENCES "User"("id") ON DELETE SET NULL ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "Activity" ADD CONSTRAINT "Activity_leadId_fkey" FOREIGN KEY ("leadId") REFERENCES "Lead"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "Activity" ADD CONSTRAINT "Activity_authorId_fkey" FOREIGN KEY ("authorId") REFERENCES "User"("id") ON DELETE RESTRICT ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "Campaign" ADD CONSTRAINT "Campaign_workspaceId_fkey" FOREIGN KEY ("workspaceId") REFERENCES "Workspace"("id") ON DELETE SET NULL ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "CampaignMetric" ADD CONSTRAINT "CampaignMetric_campaignId_fkey" FOREIGN KEY ("campaignId") REFERENCES "Campaign"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "Workflow" ADD CONSTRAINT "Workflow_userId_fkey" FOREIGN KEY ("userId") REFERENCES "User"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "WorkflowExecution" ADD CONSTRAINT "WorkflowExecution_workflowId_fkey" FOREIGN KEY ("workflowId") REFERENCES "Workflow"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "CommunityPost" ADD CONSTRAINT "CommunityPost_channelId_fkey" FOREIGN KEY ("channelId") REFERENCES "CommunityChannel"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "CommunityPost" ADD CONSTRAINT "CommunityPost_authorId_fkey" FOREIGN KEY ("authorId") REFERENCES "User"("id") ON DELETE RESTRICT ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "CommunityComment" ADD CONSTRAINT "CommunityComment_postId_fkey" FOREIGN KEY ("postId") REFERENCES "CommunityPost"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "CommunityComment" ADD CONSTRAINT "CommunityComment_authorId_fkey" FOREIGN KEY ("authorId") REFERENCES "User"("id") ON DELETE RESTRICT ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "CommunityComment" ADD CONSTRAINT "CommunityComment_parentId_fkey" FOREIGN KEY ("parentId") REFERENCES "CommunityComment"("id") ON DELETE SET NULL ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "CommunityReaction" ADD CONSTRAINT "CommunityReaction_postId_fkey" FOREIGN KEY ("postId") REFERENCES "CommunityPost"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "CommunityReaction" ADD CONSTRAINT "CommunityReaction_commentId_fkey" FOREIGN KEY ("commentId") REFERENCES "CommunityComment"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "CommunityReaction" ADD CONSTRAINT "CommunityReaction_authorId_fkey" FOREIGN KEY ("authorId") REFERENCES "User"("id") ON DELETE RESTRICT ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "CommunityProfile" ADD CONSTRAINT "CommunityProfile_userId_fkey" FOREIGN KEY ("userId") REFERENCES "User"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "Mentorship" ADD CONSTRAINT "Mentorship_mentorId_fkey" FOREIGN KEY ("mentorId") REFERENCES "CommunityProfile"("id") ON DELETE RESTRICT ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "Mentorship" ADD CONSTRAINT "Mentorship_menteeId_fkey" FOREIGN KEY ("menteeId") REFERENCES "CommunityProfile"("id") ON DELETE RESTRICT ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "Sequence" ADD CONSTRAINT "Sequence_userId_fkey" FOREIGN KEY ("userId") REFERENCES "User"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "SequenceStep" ADD CONSTRAINT "SequenceStep_sequenceId_fkey" FOREIGN KEY ("sequenceId") REFERENCES "Sequence"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "SequenceEnrollment" ADD CONSTRAINT "SequenceEnrollment_sequenceId_fkey" FOREIGN KEY ("sequenceId") REFERENCES "Sequence"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "SequenceEnrollment" ADD CONSTRAINT "SequenceEnrollment_leadId_fkey" FOREIGN KEY ("leadId") REFERENCES "Lead"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "InternalMemo" ADD CONSTRAINT "InternalMemo_userId_fkey" FOREIGN KEY ("userId") REFERENCES "User"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "AffiliatePartner" ADD CONSTRAINT "AffiliatePartner_userId_fkey" FOREIGN KEY ("userId") REFERENCES "User"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "AffiliateReferral" ADD CONSTRAINT "AffiliateReferral_affiliateId_fkey" FOREIGN KEY ("affiliateId") REFERENCES "AffiliatePartner"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "EmailCampaign" ADD CONSTRAINT "EmailCampaign_userId_fkey" FOREIGN KEY ("userId") REFERENCES "User"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "TargetedAudienceList" ADD CONSTRAINT "TargetedAudienceList_userId_fkey" FOREIGN KEY ("userId") REFERENCES "User"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "MarketGoal" ADD CONSTRAINT "MarketGoal_userId_fkey" FOREIGN KEY ("userId") REFERENCES "User"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "GoalAllocation" ADD CONSTRAINT "GoalAllocation_goalId_fkey" FOREIGN KEY ("goalId") REFERENCES "MarketGoal"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "GoalMetric" ADD CONSTRAINT "GoalMetric_goalId_fkey" FOREIGN KEY ("goalId") REFERENCES "MarketGoal"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "DistributionOpportunity" ADD CONSTRAINT "DistributionOpportunity_goalId_fkey" FOREIGN KEY ("goalId") REFERENCES "MarketGoal"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "CrossBusinessPartnership" ADD CONSTRAINT "CrossBusinessPartnership_initiatorUserId_fkey" FOREIGN KEY ("initiatorUserId") REFERENCES "User"("id") ON DELETE RESTRICT ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "CrossBusinessPartnership" ADD CONSTRAINT "CrossBusinessPartnership_partnerUserId_fkey" FOREIGN KEY ("partnerUserId") REFERENCES "User"("id") ON DELETE RESTRICT ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "DistributionSyndicate" ADD CONSTRAINT "DistributionSyndicate_leaderUserId_fkey" FOREIGN KEY ("leaderUserId") REFERENCES "User"("id") ON DELETE RESTRICT ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "SyndicateMember" ADD CONSTRAINT "SyndicateMember_syndicateId_fkey" FOREIGN KEY ("syndicateId") REFERENCES "DistributionSyndicate"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "SyndicateMember" ADD CONSTRAINT "SyndicateMember_userId_fkey" FOREIGN KEY ("userId") REFERENCES "User"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "SyndicateBountyClaim" ADD CONSTRAINT "SyndicateBountyClaim_syndicateId_fkey" FOREIGN KEY ("syndicateId") REFERENCES "DistributionSyndicate"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "ContributorReputation" ADD CONSTRAINT "ContributorReputation_userId_fkey" FOREIGN KEY ("userId") REFERENCES "User"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "AttestationCredential" ADD CONSTRAINT "AttestationCredential_userId_fkey" FOREIGN KEY ("userId") REFERENCES "User"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "BusinessEconomics" ADD CONSTRAINT "BusinessEconomics_userId_fkey" FOREIGN KEY ("userId") REFERENCES "User"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "AutonomySettings" ADD CONSTRAINT "AutonomySettings_userId_fkey" FOREIGN KEY ("userId") REFERENCES "User"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "MarketingProject" ADD CONSTRAINT "MarketingProject_userId_fkey" FOREIGN KEY ("userId") REFERENCES "User"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "WorkOrderGig" ADD CONSTRAINT "WorkOrderGig_projectId_fkey" FOREIGN KEY ("projectId") REFERENCES "MarketingProject"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "WorkOrderGig" ADD CONSTRAINT "WorkOrderGig_userId_fkey" FOREIGN KEY ("userId") REFERENCES "User"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "WorkOrderGig" ADD CONSTRAINT "WorkOrderGig_assignedTalentId_fkey" FOREIGN KEY ("assignedTalentId") REFERENCES "WorkforceTalent"("id") ON DELETE SET NULL ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "ApprovalGate" ADD CONSTRAINT "ApprovalGate_projectId_fkey" FOREIGN KEY ("projectId") REFERENCES "MarketingProject"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "ApprovalGate" ADD CONSTRAINT "ApprovalGate_userId_fkey" FOREIGN KEY ("userId") REFERENCES "User"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "CampaignBounty" ADD CONSTRAINT "CampaignBounty_userId_fkey" FOREIGN KEY ("userId") REFERENCES "User"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "BountyClaim" ADD CONSTRAINT "BountyClaim_bountyId_fkey" FOREIGN KEY ("bountyId") REFERENCES "CampaignBounty"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "BountyConversion" ADD CONSTRAINT "BountyConversion_bountyId_fkey" FOREIGN KEY ("bountyId") REFERENCES "CampaignBounty"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "BountyConversion" ADD CONSTRAINT "BountyConversion_claimId_fkey" FOREIGN KEY ("claimId") REFERENCES "BountyClaim"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "DistributorWallet" ADD CONSTRAINT "DistributorWallet_userId_fkey" FOREIGN KEY ("userId") REFERENCES "User"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "EdgeNodeConfig" ADD CONSTRAINT "EdgeNodeConfig_userId_fkey" FOREIGN KEY ("userId") REFERENCES "User"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "FederatedGradientSubmission" ADD CONSTRAINT "FederatedGradientSubmission_userId_fkey" FOREIGN KEY ("userId") REFERENCES "User"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "SovereignSmtpConfig" ADD CONSTRAINT "SovereignSmtpConfig_userId_fkey" FOREIGN KEY ("userId") REFERENCES "User"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "SovereignDataBackup" ADD CONSTRAINT "SovereignDataBackup_userId_fkey" FOREIGN KEY ("userId") REFERENCES "User"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "AdPlatformConnection" ADD CONSTRAINT "AdPlatformConnection_userId_fkey" FOREIGN KEY ("userId") REFERENCES "User"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "AdDeploymentLog" ADD CONSTRAINT "AdDeploymentLog_userId_fkey" FOREIGN KEY ("userId") REFERENCES "User"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "StoreConnection" ADD CONSTRAINT "StoreConnection_userId_fkey" FOREIGN KEY ("userId") REFERENCES "User"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "StoreProduct" ADD CONSTRAINT "StoreProduct_userId_fkey" FOREIGN KEY ("userId") REFERENCES "User"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "WhatsAppAccount" ADD CONSTRAINT "WhatsAppAccount_userId_fkey" FOREIGN KEY ("userId") REFERENCES "User"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "WhatsAppMessage" ADD CONSTRAINT "WhatsAppMessage_userId_fkey" FOREIGN KEY ("userId") REFERENCES "User"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "WhatsAppMessage" ADD CONSTRAINT "WhatsAppMessage_leadId_fkey" FOREIGN KEY ("leadId") REFERENCES "Lead"("id") ON DELETE SET NULL ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "AttributionPixelConfig" ADD CONSTRAINT "AttributionPixelConfig_userId_fkey" FOREIGN KEY ("userId") REFERENCES "User"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "VisitorTouchpoint" ADD CONSTRAINT "VisitorTouchpoint_userId_fkey" FOREIGN KEY ("userId") REFERENCES "User"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "AttributionConversion" ADD CONSTRAINT "AttributionConversion_userId_fkey" FOREIGN KEY ("userId") REFERENCES "User"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "Workspace" ADD CONSTRAINT "Workspace_ownerId_fkey" FOREIGN KEY ("ownerId") REFERENCES "User"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "WorkspaceMember" ADD CONSTRAINT "WorkspaceMember_workspaceId_fkey" FOREIGN KEY ("workspaceId") REFERENCES "Workspace"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "WorkspaceMember" ADD CONSTRAINT "WorkspaceMember_userId_fkey" FOREIGN KEY ("userId") REFERENCES "User"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "WorkspaceApprovalRequest" ADD CONSTRAINT "WorkspaceApprovalRequest_workspaceId_fkey" FOREIGN KEY ("workspaceId") REFERENCES "Workspace"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "WorkspaceApprovalRequest" ADD CONSTRAINT "WorkspaceApprovalRequest_requesterId_fkey" FOREIGN KEY ("requesterId") REFERENCES "User"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "MarketingChannelConnection" ADD CONSTRAINT "MarketingChannelConnection_workspaceId_fkey" FOREIGN KEY ("workspaceId") REFERENCES "Workspace"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "ScheduledMarketingPost" ADD CONSTRAINT "ScheduledMarketingPost_workspaceId_fkey" FOREIGN KEY ("workspaceId") REFERENCES "Workspace"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "ScheduledMarketingPost" ADD CONSTRAINT "ScheduledMarketingPost_creatorId_fkey" FOREIGN KEY ("creatorId") REFERENCES "User"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "ScheduledMarketingPostChannel" ADD CONSTRAINT "ScheduledMarketingPostChannel_postId_fkey" FOREIGN KEY ("postId") REFERENCES "ScheduledMarketingPost"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "ScheduledMarketingPostChannel" ADD CONSTRAINT "ScheduledMarketingPostChannel_channelId_fkey" FOREIGN KEY ("channelId") REFERENCES "MarketingChannelConnection"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "MarketingContentRecommendation" ADD CONSTRAINT "MarketingContentRecommendation_workspaceId_fkey" FOREIGN KEY ("workspaceId") REFERENCES "Workspace"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "StorefrontPromoBanner" ADD CONSTRAINT "StorefrontPromoBanner_workspaceId_fkey" FOREIGN KEY ("workspaceId") REFERENCES "Workspace"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "ExecutiveSession" ADD CONSTRAINT "ExecutiveSession_userId_fkey" FOREIGN KEY ("userId") REFERENCES "User"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "ExecutiveTurn" ADD CONSTRAINT "ExecutiveTurn_sessionId_fkey" FOREIGN KEY ("sessionId") REFERENCES "ExecutiveSession"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "ExecutiveActionItem" ADD CONSTRAINT "ExecutiveActionItem_sessionId_fkey" FOREIGN KEY ("sessionId") REFERENCES "ExecutiveSession"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "ExecutiveActionItem" ADD CONSTRAINT "ExecutiveActionItem_userId_fkey" FOREIGN KEY ("userId") REFERENCES "User"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "ExecutiveAutopilot" ADD CONSTRAINT "ExecutiveAutopilot_userId_fkey" FOREIGN KEY ("userId") REFERENCES "User"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "ExecutiveEvent" ADD CONSTRAINT "ExecutiveEvent_sessionId_fkey" FOREIGN KEY ("sessionId") REFERENCES "ExecutiveSession"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "ExecutiveOutcomeReview" ADD CONSTRAINT "ExecutiveOutcomeReview_sessionId_fkey" FOREIGN KEY ("sessionId") REFERENCES "ExecutiveSession"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "ExecutiveOutcomeReview" ADD CONSTRAINT "ExecutiveOutcomeReview_userId_fkey" FOREIGN KEY ("userId") REFERENCES "User"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "ExecutiveTenantLimit" ADD CONSTRAINT "ExecutiveTenantLimit_userId_fkey" FOREIGN KEY ("userId") REFERENCES "User"("id") ON DELETE CASCADE ON UPDATE CASCADE;

