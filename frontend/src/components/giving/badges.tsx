import { useTranslation } from "react-i18next";
import type { CampaignStatus, DonationStatus, SubscriptionChargeStatus, SubscriptionStatus } from "@/api/types";
import { Badge, badgeVariants } from "@/components/ui/badge";
import { cn } from "@/lib/utils";

const GOOD = "bg-success/10 text-success";
const NEUTRAL = "bg-muted text-foreground";
const WARN = "bg-sun/20 text-foreground";
const BAD = "bg-destructive/10 text-destructive";

const CAMPAIGN_TONE: Record<CampaignStatus, string> = { DRAFT: NEUTRAL, ACTIVE: GOOD, CLOSED: NEUTRAL, SUSPENDED: BAD };
const DONATION_TONE: Record<DonationStatus, string> = { PENDING_PAYMENT: WARN, CONFIRMED: GOOD, CANCELLED: NEUTRAL, REFUNDED: NEUTRAL };
const SUBSCRIPTION_TONE: Record<SubscriptionStatus, string> = { PENDING_PAYMENT: WARN, ACTIVE: GOOD, PAST_DUE: BAD, EXPIRED: NEUTRAL, CANCELLED: NEUTRAL };
const CHARGE_TONE: Record<SubscriptionChargeStatus, string> = { PENDING_PAYMENT: WARN, PAID: GOOD, CANCELLED: NEUTRAL, REFUNDED: NEUTRAL };

/** Statut de la CAMPAGNE, indépendant de celui des dons et des paiements (règle 8). */
export function CampaignStatusBadge({ status }: { status: CampaignStatus }) {
  const { t } = useTranslation();
  return (
    <span className={cn(badgeVariants({ variant: "outline" }), "border-transparent", CAMPAIGN_TONE[status])}>{t(`campaigns.status.${status}`)}</span>
  );
}

/** Statut du DON, tel que renvoyé par le serveur : « confirmé » seulement quand le serveur l'a dit. */
export function DonationStatusBadge({ status }: { status: DonationStatus }) {
  const { t } = useTranslation();
  return (
    <Badge variant="outline" className={cn("border-transparent", DONATION_TONE[status])}>
      {t(`campaigns.donation.status.${status}`)}
    </Badge>
  );
}

/** Statut de l'ABONNEMENT, indépendant de celui de la période payée et du paiement (règle 8). */
export function SubscriptionStatusBadge({ status }: { status: SubscriptionStatus }) {
  const { t } = useTranslation();
  return (
    <Badge variant="outline" className={cn("border-transparent", SUBSCRIPTION_TONE[status])}>
      {t(`subscriptions.status.${status}`)}
    </Badge>
  );
}

export function ChargeStatusBadge({ status }: { status: SubscriptionChargeStatus }) {
  const { t } = useTranslation();
  return (
    <Badge variant="outline" className={cn("border-transparent", CHARGE_TONE[status])}>
      {t(`subscriptions.charge.${status}`)}
    </Badge>
  );
}
