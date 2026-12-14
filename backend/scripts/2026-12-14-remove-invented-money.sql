-- 2026-12-14: remove invented demo data that can move money.
--
-- Run against the Pulse/web-app Postgres AFTER deploying the code that stops
-- seeding it. Part 1 only reads. Read its output before running part 2.
-- Part 2 runs in one transaction; it closes rather than deletes anything that
-- other rows point to, so history stays auditable.

-- ── Part 1: report ───────────────────────────────────────────────────────────

-- Demo bounties (never funded by anyone) and what they paid out.
SELECT b.id, b.user_id, b.title, b.status, b.escrow_total, b.escrow_remaining,
       COALESCE(SUM(c.payout_amount) FILTER (WHERE c.status = 'released'), 0) AS paid_out
FROM network_campaign_bounties b
LEFT JOIN network_bounty_conversions c ON c.bounty_id = b.id
WHERE b.user_id IN ('merchant_afro_stream','merchant_chopbox_foods','merchant_eden_haven','merchant_glow_organics','merchant_lagos_fashion','merchant_payflow_core','merchant_quickbills_saas')
GROUP BY b.id;

-- Bounties holding more escrow than was ever deposited (e.g. the old
-- automatic ₦50k+ project bounty). escrow_total should equal deposits.
SELECT b.id, b.user_id, b.title, b.status, b.escrow_total, b.escrow_remaining,
       COALESCE(d.deposited, 0) AS deposited
FROM network_campaign_bounties b
LEFT JOIN (SELECT bounty_id, SUM(amount) AS deposited FROM network_escrow_deposits GROUP BY bounty_id) d
       ON d.bounty_id = b.id
WHERE b.escrow_total > COALESCE(d.deposited, 0) + 0.01;

-- Wallets credited from unfunded escrow. Review these by hand before any payout.
SELECT c.claim_id, cl.marketer_id, c.bounty_id, c.payout_amount, c.status, c.released_at
FROM network_bounty_conversions c
JOIN network_bounty_claims cl ON cl.id = c.claim_id
JOIN network_campaign_bounties b ON b.id = c.bounty_id
LEFT JOIN (SELECT bounty_id, SUM(amount) AS deposited FROM network_escrow_deposits GROUP BY bounty_id) d
       ON d.bounty_id = b.id
WHERE c.status = 'released' AND COALESCE(d.deposited, 0) = 0;

-- Invented specialists, and any work assigned to them.
SELECT id, name, email FROM marketing_os_talent WHERE email IN (
  'chidi.designs@monigrot.com',
  'amina.video@monigrot.com',
  'tunde.copy@monigrot.com',
  'emeka.ads@monigrot.com',
  'blessing.promoter@monigrot.com',
  'yemi.seo@monigrot.com',
  'ngozi.influence@monigrot.com',
  'kolade.email@monigrot.com',
  'fatima.photo@monigrot.com',
  'dapo.strategy@monigrot.com',
  'zainab.community@monigrot.com',
  'seun.whatsapp@monigrot.com',
  'obinna.research@monigrot.com',
  'aisha.script@monigrot.com',
  'rotimi.social@monigrot.com',
  'miriam.data@monigrot.com',
  'kingsley.sales@monigrot.com',
  'taiwo.affiliate@monigrot.com',
  'chiamaka.pr@monigrot.com',
  'dami.motion@monigrot.com',
  'kester.qa@monigrot.com',
  'tariq.clipping@monigrot.com');
SELECT g.id, g.title, g.status, g.assigned_talent_id
FROM marketing_os_gigs g JOIN marketing_os_talent t ON t.id = g.assigned_talent_id
WHERE t.email IN (
  'chidi.designs@monigrot.com',
  'amina.video@monigrot.com',
  'tunde.copy@monigrot.com',
  'emeka.ads@monigrot.com',
  'blessing.promoter@monigrot.com',
  'yemi.seo@monigrot.com',
  'ngozi.influence@monigrot.com',
  'kolade.email@monigrot.com',
  'fatima.photo@monigrot.com',
  'dapo.strategy@monigrot.com',
  'zainab.community@monigrot.com',
  'seun.whatsapp@monigrot.com',
  'obinna.research@monigrot.com',
  'aisha.script@monigrot.com',
  'rotimi.social@monigrot.com',
  'miriam.data@monigrot.com',
  'kingsley.sales@monigrot.com',
  'taiwo.affiliate@monigrot.com',
  'chiamaka.pr@monigrot.com',
  'dami.motion@monigrot.com',
  'kester.qa@monigrot.com',
  'tariq.clipping@monigrot.com');

-- ── Part 2: fix (review part 1 first) ────────────────────────────────────────
BEGIN;

-- Close demo bounties and empty their invented escrow.
UPDATE network_campaign_bounties
SET status = 'closed', escrow_remaining = 0
WHERE user_id IN ('merchant_afro_stream','merchant_chopbox_foods','merchant_eden_haven','merchant_glow_organics','merchant_lagos_fashion','merchant_payflow_core','merchant_quickbills_saas');

-- Bounties with no deposit at all go back to waiting for real funding.
-- (Bounties with some deposits but too much escrow are left for manual review.)
UPDATE network_campaign_bounties b
SET escrow_total = 0, escrow_remaining = 0, status = 'awaiting_funding'
WHERE b.escrow_total > 0
  AND b.user_id NOT IN ('merchant_afro_stream','merchant_chopbox_foods','merchant_eden_haven','merchant_glow_organics','merchant_lagos_fashion','merchant_payflow_core','merchant_quickbills_saas')
  AND NOT EXISTS (SELECT 1 FROM network_escrow_deposits d WHERE d.bounty_id = b.id);

-- Unassign invented specialists from open work, then remove them.
UPDATE marketing_os_gigs SET assigned_talent_id = NULL
WHERE status NOT IN ('paid', 'merchant_approved')
  AND assigned_talent_id IN (SELECT id FROM marketing_os_talent WHERE email IN (
  'chidi.designs@monigrot.com',
  'amina.video@monigrot.com',
  'tunde.copy@monigrot.com',
  'emeka.ads@monigrot.com',
  'blessing.promoter@monigrot.com',
  'yemi.seo@monigrot.com',
  'ngozi.influence@monigrot.com',
  'kolade.email@monigrot.com',
  'fatima.photo@monigrot.com',
  'dapo.strategy@monigrot.com',
  'zainab.community@monigrot.com',
  'seun.whatsapp@monigrot.com',
  'obinna.research@monigrot.com',
  'aisha.script@monigrot.com',
  'rotimi.social@monigrot.com',
  'miriam.data@monigrot.com',
  'kingsley.sales@monigrot.com',
  'taiwo.affiliate@monigrot.com',
  'chiamaka.pr@monigrot.com',
  'dami.motion@monigrot.com',
  'kester.qa@monigrot.com',
  'tariq.clipping@monigrot.com'));
DELETE FROM marketing_os_talent t
WHERE t.email IN (
  'chidi.designs@monigrot.com',
  'amina.video@monigrot.com',
  'tunde.copy@monigrot.com',
  'emeka.ads@monigrot.com',
  'blessing.promoter@monigrot.com',
  'yemi.seo@monigrot.com',
  'ngozi.influence@monigrot.com',
  'kolade.email@monigrot.com',
  'fatima.photo@monigrot.com',
  'dapo.strategy@monigrot.com',
  'zainab.community@monigrot.com',
  'seun.whatsapp@monigrot.com',
  'obinna.research@monigrot.com',
  'aisha.script@monigrot.com',
  'rotimi.social@monigrot.com',
  'miriam.data@monigrot.com',
  'kingsley.sales@monigrot.com',
  'taiwo.affiliate@monigrot.com',
  'chiamaka.pr@monigrot.com',
  'dami.motion@monigrot.com',
  'kester.qa@monigrot.com',
  'tariq.clipping@monigrot.com')
  AND NOT EXISTS (SELECT 1 FROM marketing_os_gigs g WHERE g.assigned_talent_id = t.id);

-- Same people in the web app's table, if they were copied there.
DELETE FROM "WorkforceTalent" t
WHERE t.email IN (
  'chidi.designs@monigrot.com',
  'amina.video@monigrot.com',
  'tunde.copy@monigrot.com',
  'emeka.ads@monigrot.com',
  'blessing.promoter@monigrot.com',
  'yemi.seo@monigrot.com',
  'ngozi.influence@monigrot.com',
  'kolade.email@monigrot.com',
  'fatima.photo@monigrot.com',
  'dapo.strategy@monigrot.com',
  'zainab.community@monigrot.com',
  'seun.whatsapp@monigrot.com',
  'obinna.research@monigrot.com',
  'aisha.script@monigrot.com',
  'rotimi.social@monigrot.com',
  'miriam.data@monigrot.com',
  'kingsley.sales@monigrot.com',
  'taiwo.affiliate@monigrot.com',
  'chiamaka.pr@monigrot.com',
  'dami.motion@monigrot.com',
  'kester.qa@monigrot.com',
  'tariq.clipping@monigrot.com')
  AND NOT EXISTS (SELECT 1 FROM "WorkOrderGig" g WHERE g."assignedTalentId" = t.id);

COMMIT;
