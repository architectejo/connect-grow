import { useTranslation } from "react-i18next";
import { lazy, Suspense, useEffect, type ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, Navigate, Route, Routes, useLocation, useParams } from "react-router-dom";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { Toaster } from "@/components/ui/sonner";
import { TooltipProvider } from "@/components/ui/tooltip";
import Index from "./pages/Index.tsx";
import { ThemeProvider } from "./components/theme-provider";
import { AuthProvider } from "./contexts/AuthContext";
import { ActiveContextProvider, useActiveContext } from "./contexts/ActiveContextContext";
import { BottomNav } from "./components/layout/BottomNav";
import { OfflineBanner } from "./components/common/OfflineBanner";
import { PwaUpdater } from "./components/layout/PwaUpdater";
import { RouteFallback } from "./components/layout/RouteFallback";
import { ScrollManager } from "./components/layout/ScrollManager";
import { shouldRetryQuery } from "./lib/errors";
import { sellerPath } from "./lib/post";

// Chaque page est un fichier JavaScript séparé, téléchargé à la première visite (réseau 3G, CDC 4.1).
// Seule l'accueil, première page vue, reste dans le paquet initial.
const loadMarketplace = () => import("./pages/Marketplace.tsx");
const loadPostDetail = () => import("./pages/PostDetail.tsx");

const Marketplace = lazy(loadMarketplace);
const PostDetail = lazy(loadPostDetail);
const Login = lazy(() => import("./pages/Login.tsx"));
const Register = lazy(() => import("./pages/Register.tsx"));
const ForgotPassword = lazy(() => import("./pages/ForgotPassword.tsx"));
const Dashboard = lazy(() => import("./pages/Dashboard.tsx"));
const PostEditor = lazy(() => import("./pages/PostEditor.tsx"));
const Trash = lazy(() => import("./pages/Trash.tsx"));
const Favorites = lazy(() => import("./pages/Favorites.tsx"));
const Notifications = lazy(() => import("./pages/Notifications.tsx"));
const Settings = lazy(() => import("./pages/Settings.tsx"));
const Profiles = lazy(() => import("./pages/Profiles.tsx"));
const OrganizationNew = lazy(() => import("./pages/OrganizationNew.tsx"));
const OrganizationHome = lazy(() => import("./pages/OrganizationHome.tsx"));
const OrganizationEdit = lazy(() => import("./pages/OrganizationEdit.tsx"));
const OrganizationTeam = lazy(() => import("./pages/OrganizationTeam.tsx"));
const OrganizationInvitation = lazy(() => import("./pages/OrganizationInvitation.tsx"));
const OrganizationVerification = lazy(() => import("./pages/OrganizationVerification.tsx"));
const Messages = lazy(() => import("./pages/Messages.tsx"));
const Businesses = lazy(() => import("./pages/Businesses.tsx"));
const OrganizationPublicPage = lazy(() => import("./pages/OrganizationPublicPage.tsx"));
const Following = lazy(() => import("./pages/Following.tsx"));
const SellerRoute = lazy(() => import("./pages/SellerRoute.tsx"));
const NotFound = lazy(() => import("./pages/NotFound.tsx"));
const Plans = lazy(() => import("./pages/Plans.tsx"));
const PlanCheckout = lazy(() => import("./pages/PlanCheckout.tsx"));
const Promote = lazy(() => import("./pages/Promote.tsx"));
const Billing = lazy(() => import("./pages/Billing.tsx"));
const PaymentTracking = lazy(() => import("./pages/PaymentTracking.tsx"));
// Galerie des composants, disponible uniquement en développement
const DesignSystem = import.meta.env.DEV ? lazy(() => import("./pages/DesignSystem.tsx")) : null;

/** Ancien lien `/u/:id` : un identifiant de compte, donc un profil personnel. */
const LegacySellerRedirect = () => {
  const { id } = useParams();
  return <Navigate to={sellerPath("USER", id ?? "")} replace />;
};

/** Ancienne page `/verification` : la vérification appartient désormais à une organisation. */
const VerificationRedirect = () => {
  const { active } = useActiveContext();
  return <Navigate to={active.type === "ORGANIZATION" ? `/organizations/${active.id}/verification` : "/profiles"} replace />;
};

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      // Réseau 3G instable : peu de nouvelles tentatives, pas de rechargement au retour sur l'onglet
      // 4xx (dont 429) : jamais relancé automatiquement ; une seule nouvelle tentative sinon
      retry: shouldRetryQuery,
      staleTime: 30 * 1000,
      refetchOnWindowFocus: false,
    },
  },
});

/** Précharge les pages les plus visitées quand le navigateur n'a rien d'autre à faire. */
function usePrefetchLikelyRoutes() {
  useEffect(() => {
    const connection = (navigator as Navigator & { connection?: { saveData?: boolean } }).connection;
    if (connection?.saveData) return; // L'utilisateur a demandé à économiser ses données
    const prefetch = () => {
      loadMarketplace();
      loadPostDetail();
    };
    // Seulement une fois la page chargée : ne pas concurrencer le premier affichage sur une 3G
    let idleId: number | undefined;
    let timer: number | undefined;
    const schedule = () => {
      if (typeof window.requestIdleCallback === "function") idleId = window.requestIdleCallback(prefetch, { timeout: 10000 });
      else timer = window.setTimeout(prefetch, 3000);
    };
    if (document.readyState === "complete") schedule();
    else window.addEventListener("load", schedule, { once: true });
    return () => {
      window.removeEventListener("load", schedule);
      if (idleId !== undefined) window.cancelIdleCallback(idleId);
      if (timer !== undefined) window.clearTimeout(timer);
    };
  }, []);
}

/** Une page qui plante n'emporte pas le reste ; changer de page efface l'erreur. */
const RouteBoundary = ({ children }: { children: ReactNode }) => {
  const { pathname } = useLocation();
  return <ErrorBoundary resetKey={pathname}>{children}</ErrorBoundary>;
};

const App = () => {
  const { t } = useTranslation();
  usePrefetchLikelyRoutes();

  return (
    <ErrorBoundary>
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <ActiveContextProvider>
        <ThemeProvider defaultTheme="light" storageKey="vite-ui-theme">
          <TooltipProvider>
            <Toaster />
            <PwaUpdater />
            <OfflineBanner />
            {/* startTransition : la page actuelle reste affichée pendant le téléchargement de la suivante */}
            <BrowserRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
              <a
                href="#contenu"
                className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-[70] focus:rounded-lg focus:bg-primary focus:px-4 focus:py-2 focus:text-sm focus:font-semibold focus:text-primary-foreground"
              >
                {t("a11y.skipToContent")}
              </a>
              <ScrollManager />
              <RouteBoundary>
              <Suspense fallback={<RouteFallback />}>
                <Routes>
                  <Route path="/" element={<Index />} />
                  <Route path="/login" element={<Login />} />
                  <Route path="/register" element={<Register />} />
                  <Route path="/forgot-password" element={<ForgotPassword />} />
                  <Route path="/dashboard" element={<Dashboard />} />
                  <Route path="/marketplace" element={<Marketplace />} />
                  <Route path="/businesses" element={<Businesses />} />
                  <Route path="/post/:id" element={<PostDetail />} />
                  <Route path="/seller/:contextType/:id" element={<SellerRoute />} />
                  <Route path="/u/:id" element={<LegacySellerRedirect />} />
                  <Route path="/create-post" element={<PostEditor />} />
                  <Route path="/edit-post/:id" element={<PostEditor />} />
                  <Route path="/trash" element={<Trash />} />
                  <Route path="/favorites" element={<Favorites />} />
                  <Route path="/notifications" element={<Notifications />} />
                  <Route path="/settings" element={<Settings />} />
                  <Route path="/verification" element={<VerificationRedirect />} />
                  <Route path="/profiles" element={<Profiles />} />
                  <Route path="/organizations/new" element={<OrganizationNew />} />
                  <Route path="/organizations/:id" element={<OrganizationHome />} />
                  <Route path="/organizations/:id/page" element={<OrganizationPublicPage />} />
                  <Route path="/following" element={<Following />} />
                  <Route path="/plans" element={<Plans />} />
                  <Route path="/plans/:code" element={<PlanCheckout />} />
                  <Route path="/promote/:targetType/:id" element={<Promote />} />
                  <Route path="/billing" element={<Billing />} />
                  <Route path="/billing/purchases/:id" element={<PaymentTracking kind="purchase" />} />
                  <Route path="/billing/promotions/:id" element={<PaymentTracking kind="promotion" />} />
                  <Route path="/organizations/:id/edit" element={<OrganizationEdit />} />
                  <Route path="/organizations/:id/team" element={<OrganizationTeam />} />
                  <Route path="/organizations/:id/verification" element={<OrganizationVerification />} />
                  {/* Publique, hors RequireAuth : le jeton est dans le fragment (#token=), jamais dans le chemin */}
                  <Route path="/organization-invitation" element={<OrganizationInvitation />} />
                  <Route path="/profile" element={<Navigate to="/settings" replace />} />
                  <Route path="/messages" element={<Messages />} />
                  {DesignSystem && <Route path="/design" element={<DesignSystem />} />}
                  <Route path="*" element={<NotFound />} />
                </Routes>
              </Suspense>
              </RouteBoundary>
              <BottomNav />
            </BrowserRouter>
          </TooltipProvider>
        </ThemeProvider>
        </ActiveContextProvider>
      </AuthProvider>
    </QueryClientProvider>
    </ErrorBoundary>
  );
};

export default App;
