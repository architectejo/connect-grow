import { Link, useParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { CalendarDays, Layers, MapPin, MessageCircle, Package, SearchX, Users } from "lucide-react";
import { FollowButton } from "@/components/organization-page/FollowButton";
import { ReviewsTab } from "@/components/organization-page/ReviewsTab";
import { ownerPlansPath } from "@/lib/giving";
import type { SellerContextType } from "@/api/types";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { AppShell } from "@/components/layout/AppShell";
import {
  EmptyState,
  ErrorState,
  PostCard,
  PostGrid,
  PostGridSkeleton,
  RatingBlock,
  SellerTypeBadge,
  ShareMenu,
  UserAvatar,
  VerifiedClaims,
} from "@/components/common";
import { useActiveContext } from "@/contexts/ActiveContextContext";
import { useAuth } from "@/contexts/AuthContext";
import { useCities, usePosts, useSellerProfile, useShareMeta, useToggleFavorite } from "@/hooks/use-marketplace";
import { usePageMeta } from "@/hooks/use-page-meta";
import { httpStatus } from "@/lib/errors";
import { formatMonthYear } from "@/lib/format";
import { mediaUrl } from "@/lib/media";
import { sellerPath } from "@/lib/post";
import { serverSellerShareUrl, shareUrl } from "@/lib/share";

const TYPES: Record<string, SellerContextType> = { user: "USER", provider: "PROVIDER", organization: "ORGANIZATION" };

/**
 * Page publique d'un vendeur (ADR 0006 §9.7) : personnel, prestataire ou organisation. Elle ne montre ni
 * coordonnées, ni adresse exacte, ni membres (jamais fournis par l'API) ; le contact se fait depuis une offre.
 */
const SellerProfile = () => {
  const { t } = useTranslation();
  const { contextType, id } = useParams();
  const type = TYPES[(contextType ?? "").toLowerCase()];
  const { user } = useAuth();
  const { contexts } = useActiveContext();
  const profile = useSellerProfile(type, id);
  const { data: posts = [], isLoading: postsLoading, isError: postsError, refetch: refetchPosts } = usePosts(
    { seller: id, seller_type: type, ordering: "-created_at" },
    undefined,
    { enabled: !!type && !!id && profile.isSuccess },
  );
  const { data: cities = [] } = useCities();
  const toggleFavorite = useToggleFavorite();
  const { data: shareMeta } = useShareMeta(`sellers/${type?.toLowerCase()}/${id}`, !!type && !!id && profile.isSuccess);
  const url = type && id ? shareUrl(shareMeta?.url, sellerPath(type, id)) : undefined;
  usePageMeta(
    profile.data && {
      title: shareMeta?.title ?? profile.data.display_name,
      description: shareMeta?.description ?? profile.data.description,
      image: shareMeta?.image ?? mediaUrl(profile.data.photo),
      url,
      siteName: shareMeta?.site_name,
      locale: shareMeta?.locale,
    },
  );

  if (!type) return <SellerNotFound />;

  if (profile.isLoading) {
    return (
      <AppShell>
        <Skeleton className="h-36 w-full rounded-2xl" />
        <div className="-mt-10 flex items-end gap-4 px-4">
          <Skeleton className="h-24 w-24 rounded-2xl border-4 border-background" />
          <Skeleton className="mb-2 h-6 w-48" />
        </div>
        <PostGridSkeleton count={6} className="mt-10" />
      </AppShell>
    );
  }

  if (profile.isError) {
    if (httpStatus(profile.error) === 404) return <SellerNotFound />;
    return (
      <AppShell>
        <ErrorState onRetry={() => profile.refetch()} isRetrying={profile.isRefetching} />
      </AppShell>
    );
  }

  const seller = profile.data;
  const shape = seller.context_type === "ORGANIZATION" ? "square" : "circle";
  const since = seller.member_since ? t("rating.memberSince", { date: formatMonthYear(seller.member_since) }) : undefined;
  const city = cities.find((c) => c.id === seller.city_id);
  const commune = city?.communes.find((c) => c.id === seller.commune_id);
  const location = [commune?.name, city?.name].filter(Boolean).join(", ");
  // Mon propre profil : lien de modification vers l'écran qui le gère
  const mine =
    seller.context_type === "USER"
      ? user?.id === seller.context_id
      : contexts.some((c) => c.type === seller.context_type && c.id === seller.context_id);
  const editPath =
    seller.context_type === "ORGANIZATION" ? `/organizations/${seller.context_id}/edit` : seller.context_type === "PROVIDER" ? "/profiles" : "/settings";

  return (
    <AppShell>
      <section className="overflow-hidden rounded-2xl border bg-card shadow-soft">
        <div className="relative h-28 gradient-hero md:h-40" aria-hidden>
          <div className="absolute -right-10 -top-10 h-48 w-48 rounded-full bg-sun/25 blur-3xl" />
        </div>
        <div className="px-5 pb-6 md:px-8">
          <div data-testid="profile-avatar" className="relative z-10 -mt-12 w-fit md:-mt-14">
            <UserAvatar src={seller.photo} name={seller.display_name} size="xl" shape={shape} className="ring-4 ring-card" />
          </div>
          <div data-testid="profile-header" className="mt-3 flex flex-col gap-4 bg-card text-card-foreground md:flex-row md:items-start md:justify-between">
            <div className="flex min-w-0 items-end gap-4">
              <div className="min-w-0 space-y-1.5">
                <h1 className="break-words text-2xl font-extrabold text-foreground md:text-3xl" title={seller.display_name}>
                  {seller.display_name}
                </h1>
                <SellerTypeBadge contextType={seller.context_type} orgType={seller.org_type} />
              </div>
            </div>

            <div className="flex flex-wrap items-start gap-2">
              {seller.context_type !== "USER" && !mine && (
                <FollowButton
                  type={seller.context_type === "ORGANIZATION" ? "organization" : "provider"}
                  id={seller.context_id}
                  name={seller.display_name}
                />
              )}
              {!mine && seller.active_offers_count > 0 && (
                <Button asChild variant="outline">
                  <a href="#annonces-titre" title={t("seller.contactHint")}>
                    <MessageCircle aria-hidden /> {t("seller.contactViaOffer")}
                  </a>
                </Button>
              )}
              {mine && (
                <Button asChild variant="outline">
                  <Link to={editPath}>{t("seller.editMine")}</Link>
                </Button>
              )}
              <ShareMenu
                url={serverSellerShareUrl(type!, id!, url!)}
                title={t("seller.shareTitle", { name: seller.display_name })}
                label={t("seller.share")}
                className="h-10 w-10"
              />
            </div>
          </div>

          <VerifiedClaims claims={seller.verified_claims} className="mt-4" />

          <RatingBlock kind="seller" rating={seller.seller_rating} className="mt-4 sm:max-w-xs" footer={since} />

          {seller.description && (
            <p className="mt-4 max-w-2xl whitespace-pre-line text-sm leading-relaxed text-muted-foreground">{seller.description}</p>
          )}

          {(location || seller.category || seller.followers_count != null || seller.member_since_year != null) && (
            <ul className="mt-4 flex flex-wrap items-center gap-x-4 gap-y-2 text-sm text-muted-foreground" data-testid="seller-facts">
              {location && (
                <li className="flex items-center gap-1.5">
                  <MapPin className="h-4 w-4" aria-hidden />
                  <span className="sr-only">{t("seller.location")} : </span>
                  {location}
                </li>
              )}
              {seller.category && (
                <li>
                  <Link
                    to={`/marketplace?category=${seller.category.id}`}
                    title={t("seller.categoryLink", { name: seller.category.name })}
                    className="inline-flex rounded-full border bg-muted px-2.5 py-0.5 text-xs font-semibold text-foreground hover:bg-accent"
                  >
                    {seller.category.name}
                  </Link>
                </li>
              )}
              {seller.followers_count != null && (
                <li className="flex items-center gap-1.5">
                  <Users className="h-4 w-4" aria-hidden />
                  {t("seller.followersCount", { count: seller.followers_count })}
                </li>
              )}
              {seller.member_since_year != null && (
                <li className="flex items-center gap-1.5">
                  <CalendarDays className="h-4 w-4" aria-hidden />
                  {t("seller.memberSinceYear", { year: seller.member_since_year })}
                </li>
              )}
            </ul>
          )}

          <p className="mt-5 flex items-center gap-2 text-sm font-medium">
            <Package className="h-4 w-4 text-muted-foreground" aria-hidden />
            {t("seller.offersCount", { count: seller.active_offers_count })}
          </p>
        </div>
      </section>

      {seller.context_type !== "USER" && (
        <p className="mt-4">
          <Button asChild variant="outline">
            <Link to={ownerPlansPath(seller.context_type, seller.context_id)}>
              <Layers aria-hidden /> {t("seller.plansLink")}
            </Link>
          </Button>
        </p>
      )}

      <section aria-labelledby="annonces-titre" className="mt-10">
        <h2 id="annonces-titre" className="mb-5 text-xl font-extrabold md:text-2xl">
          {t("seller.offersTitle")}
        </h2>
        {postsLoading ? (
          <PostGridSkeleton count={6} />
        ) : postsError ? (
          <ErrorState onRetry={() => refetchPosts()} />
        ) : posts.length === 0 ? (
          <EmptyState icon={Package} title={t("seller.noOffers")} />
        ) : (
          <PostGrid>
            {posts.map((post) => (
              <PostCard key={post.id} post={post} hideSeller isFavorite={post.is_favorited} onToggleFavorite={toggleFavorite} />
            ))}
          </PostGrid>
        )}
      </section>

      <section aria-labelledby="avis-titre" className="mt-10">
        <h2 id="avis-titre" className="mb-5 text-xl font-extrabold md:text-2xl">
          {t("seller.reviewsTitle")}
        </h2>
        <ReviewsTab orgId={seller.context_id} />
      </section>
    </AppShell>
  );
};

function SellerNotFound() {
  const { t } = useTranslation();
  return (
    <AppShell>
      <EmptyState
        icon={SearchX}
        title={t("seller.notFound")}
        action={
          <Button asChild variant="outline">
            <Link to="/marketplace">{t("seller.seeMarketplace")}</Link>
          </Button>
        }
      />
    </AppShell>
  );
}

export default SellerProfile;
