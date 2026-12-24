import { Link, useParams, useSearchParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Package, SearchX, Users } from "lucide-react";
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
import { AboutTab } from "@/components/organization-page/AboutTab";
import { FollowButton } from "@/components/organization-page/FollowButton";
import { OrganizationCampaigns, OrganizationEvents, OrganizationJobs, OrganizationPlans, OrganizationTenders } from "@/components/organization-page/OrganizationPublications";
import { PostsTab } from "@/components/organization-page/PostsTab";
import { ReviewsTab } from "@/components/organization-page/ReviewsTab";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useActiveContext } from "@/contexts/ActiveContextContext";
import { usePosts, useShareMeta, useToggleFavorite } from "@/hooks/use-marketplace";
import { useOrganizationPage } from "@/hooks/use-organization-page";
import { useOrganizationBadges } from "@/hooks/use-organizations";
import { usePageMeta } from "@/hooks/use-page-meta";
import { httpStatus } from "@/lib/errors";
import { formatMonthYear } from "@/lib/format";
import { mediaUrl } from "@/lib/media";
import { canPostIn } from "@/lib/organization-page";
import { sellerPath } from "@/lib/post";
import { serverSellerShareUrl, shareUrl } from "@/lib/share";

function OffersTab({ orgId }: { orgId: string }) {
  const { t } = useTranslation();
  const toggleFavorite = useToggleFavorite();
  const offers = usePosts({ seller: orgId, seller_type: "ORGANIZATION", ordering: "-created_at" });
  if (offers.isLoading) return <PostGridSkeleton count={4} />;
  if (offers.isError) return <ErrorState onRetry={() => void offers.refetch()} />;
  const posts = offers.data ?? [];
  if (posts.length === 0) return <EmptyState icon={Package} title={t("orgPage.offers.empty")} />;
  return (
    <PostGrid>
      {posts.map((post) => (
        <PostCard key={post.id} post={post} hideSeller isFavorite={post.is_favorited} onToggleFavorite={toggleFavorite} />
      ))}
    </PostGrid>
  );
}

function PageNotFound() {
  const { t } = useTranslation();
  return (
    <AppShell>
      <EmptyState
        icon={SearchX}
        title={t("orgPage.notFound")}
        action={
          <Button asChild variant="outline">
            <Link to="/businesses">{t("orgPage.seeDirectory")}</Link>
          </Button>
        }
      />
    </AppShell>
  );
}

const TABS = ["posts", "offers", "events", "subscriptions", "campaigns", "jobs", "tenders", "reviews", "about"] as const;

/**
 * Page publique « façon réseau social » d'une organisation (L1-03, L1-07). Aucune donnée privée : l'API ne fournit ni
 * adresse exacte, ni coordonnées, ni membres. La note est celle du contexte (règle 4) ; les mentions de vérification disent
 * ce qui a été vérifié (règle 3). L'onglet ouvert est dans l'adresse (`?tab=`) : il survit au retour depuis une fiche.
 */
const OrganizationPublicPage = () => {
  const { t } = useTranslation();
  const { id } = useParams();
  const page = useOrganizationPage(id);
  const badges = useOrganizationBadges(id);
  const { contexts } = useActiveContext();
  const [searchParams, setSearchParams] = useSearchParams();
  const requestedTab = searchParams.get("tab");
  // Le lien partagé est le chemin canonique du vendeur (`/seller/organization/<id>`), pas celui de cette route
  const { data: shareMeta } = useShareMeta(`sellers/organization/${id}`, page.isSuccess);
  const url = shareUrl(shareMeta?.url, sellerPath("ORGANIZATION", id ?? ""));
  usePageMeta(
    page.data && {
      title: shareMeta?.title ?? page.data.display_name,
      description: shareMeta?.description ?? page.data.description,
      image: shareMeta?.image ?? mediaUrl(page.data.photo),
      url,
      siteName: shareMeta?.site_name,
      locale: shareMeta?.locale,
    },
  );

  if (page.isLoading) {
    return (
      <AppShell>
        <div role="status" aria-busy>
          <span className="sr-only">{t("states.loadingPage")}</span>
          <Skeleton className="h-36 w-full rounded-2xl" />
          <div className="-mt-10 flex items-end gap-4 px-4">
            <Skeleton className="h-24 w-24 rounded-2xl border-4 border-background" />
            <Skeleton className="mb-2 h-6 w-48" />
          </div>
        </div>
      </AppShell>
    );
  }
  if (page.isError) {
    if (httpStatus(page.error) === 404) return <PageNotFound />;
    return (
      <AppShell>
        <ErrorState onRetry={() => void page.refetch()} isRetrying={page.isRefetching} />
      </AppShell>
    );
  }

  const org = page.data;
  const canPost = canPostIn(contexts, org.context_id);
  const isMember = contexts.some((c) => c.type === "ORGANIZATION" && c.id === org.context_id);
  // Seule une ONG peut lancer une campagne (CDC §3.12, contrôlé par le serveur) : pas d'onglet ni de requête sinon.
  // Un lien `?tab=campaigns` vers une autre organisation, comme une valeur inconnue, retombe sur le fil.
  const isNgo = org.org_type === "ONG";
  const activeTab = TABS.find((value) => value === requestedTab && (value !== "campaigns" || isNgo)) ?? "posts";
  const openTab = (value: string) =>
    setSearchParams(
      (previous) => {
        const next = new URLSearchParams(previous);
        if (value === "posts") next.delete("tab");
        else next.set("tab", value);
        return next;
      },
      { replace: true },
    );

  return (
    <AppShell>
      <section className="overflow-hidden rounded-2xl border bg-card shadow-soft">
        {/* `cover` est toujours null pour l'instant : fond par défaut */}
        {org.cover ? (
          <img src={mediaUrl(org.cover)} alt="" loading="lazy" className="h-28 w-full object-cover md:h-40" />
        ) : (
          <div className="relative h-28 gradient-hero md:h-40" aria-hidden>
            <div className="absolute -right-10 -top-10 h-48 w-48 rounded-full bg-sun/25 blur-3xl" />
          </div>
        )}
        <div className="px-5 pb-6 md:px-8">
          <div data-testid="profile-avatar" className="relative z-10 -mt-12 w-fit md:-mt-14">
            <UserAvatar src={org.photo} name={org.display_name} size="xl" shape="square" className="ring-4 ring-card" />
          </div>
          <div data-testid="profile-header" className="mt-3 flex flex-col gap-4 bg-card text-card-foreground md:flex-row md:items-start md:justify-between">
            <div className="flex min-w-0 items-end gap-4">
              <div className="min-w-0 space-y-1.5">
                <h1 className="break-words text-2xl font-extrabold text-foreground md:text-3xl" title={org.display_name}>
                  {org.display_name}
                </h1>
                <SellerTypeBadge contextType="ORGANIZATION" orgType={org.org_type} />
              </div>
            </div>
            <div className="flex flex-wrap items-start gap-2">
              {isMember && (
                <Button asChild variant="outline">
                  <Link to={`/organizations/${org.context_id}/edit`}>{t("seller.editMine")}</Link>
                </Button>
              )}
              <FollowButton type="organization" id={org.context_id} name={org.display_name} />
              <ShareMenu
                url={serverSellerShareUrl("organization", id ?? "", url)}
                title={t("seller.shareTitle", { name: org.display_name })}
                label={t("seller.share")}
                className="h-10 w-10"
              />
            </div>
          </div>

          <p className="mt-4 flex flex-wrap items-center gap-x-4 gap-y-1 text-sm font-medium">
            <span className="inline-flex items-center gap-1.5">
              <Users className="h-4 w-4 text-muted-foreground" aria-hidden />
              {t("orgPage.followersCount", { count: org.followers_count })}
            </span>
            <span>{t("orgPage.postsCount", { count: org.posts_count })}</span>
            <span>{t("seller.offersCount", { count: org.active_offers_count })}</span>
          </p>

          <VerifiedClaims claims={badges.data?.badges ?? org.verified_claims} className="mt-4" />
          <RatingBlock
            kind="seller"
            rating={org.seller_rating}
            className="mt-4 sm:max-w-xs"
            footer={org.member_since ? t("rating.memberSince", { date: formatMonthYear(org.member_since) }) : undefined}
          />
        </div>
      </section>

      <Tabs value={activeTab} onValueChange={openTab} className="mt-6">
        <TabsList aria-label={t("orgPage.tabsLabel")} className="h-auto w-full flex-wrap justify-start gap-1 sm:w-auto [&>*]:min-h-11">
          <TabsTrigger value="posts">{t("orgPage.tabs.posts")}</TabsTrigger>
          <TabsTrigger value="offers">{t("orgPage.tabs.offers")}</TabsTrigger>
          <TabsTrigger value="events">{t("orgPage.tabs.events")}</TabsTrigger>
          <TabsTrigger value="subscriptions">{t("orgPage.tabs.subscriptions")}</TabsTrigger>
          {isNgo && <TabsTrigger value="campaigns">{t("orgPage.tabs.campaigns")}</TabsTrigger>}
          <TabsTrigger value="jobs">{t("orgPage.tabs.jobs")}</TabsTrigger>
          <TabsTrigger value="tenders">{t("orgPage.tabs.tenders")}</TabsTrigger>
          <TabsTrigger value="reviews">{t("orgPage.tabs.reviews")}</TabsTrigger>
          <TabsTrigger value="about">{t("orgPage.tabs.about")}</TabsTrigger>
        </TabsList>
        <TabsContent value="posts" className="mt-4">
          <PostsTab orgId={org.context_id} canPost={canPost} />
        </TabsContent>
        <TabsContent value="offers" className="mt-4">
          <OffersTab orgId={org.context_id} />
        </TabsContent>
        <TabsContent value="events" className="mt-4">
          {activeTab === "events" && <OrganizationEvents orgId={org.context_id} />}
        </TabsContent>
        <TabsContent value="subscriptions" className="mt-4">
          {activeTab === "subscriptions" && <OrganizationPlans orgId={org.context_id} />}
        </TabsContent>
        {isNgo && (
          <TabsContent value="campaigns" className="mt-4">
            {activeTab === "campaigns" && <OrganizationCampaigns orgId={org.context_id} />}
          </TabsContent>
        )}
        <TabsContent value="jobs" className="mt-4">
          {activeTab === "jobs" && <OrganizationJobs orgId={org.context_id} />}
        </TabsContent>
        <TabsContent value="tenders" className="mt-4">
          {activeTab === "tenders" && <OrganizationTenders orgId={org.context_id} />}
        </TabsContent>
        <TabsContent value="reviews" className="mt-4">
          <ReviewsTab orgId={org.context_id} />
        </TabsContent>
        <TabsContent value="about" className="mt-4">
          <AboutTab page={org} />
        </TabsContent>
      </Tabs>
    </AppShell>
  );
};

export default OrganizationPublicPage;
