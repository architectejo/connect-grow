import { Navigate, useLocation, useParams } from "react-router-dom";
import { RouteFallback } from "@/components/layout/RouteFallback";
import { useOrganizationPage } from "@/hooks/use-organization-page";
import SellerProfile from "./SellerProfile";

/**
 * `/seller/organization/<id>` (offres, annuaire, notification « Nouvelle publication », contrat DEMO-A §1.3) mène à la
 * page de l'organisation quand elle existe, paramètres compris (`?tab=`). Sinon (404 : sans page ou dormante, panne) ou pour
 * un autre type de vendeur, le profil public habituel reste affiché.
 */
const SellerRoute = () => {
  const { contextType, id } = useParams();
  const { search } = useLocation();
  const isOrganization = contextType?.toLowerCase() === "organization";
  const page = useOrganizationPage(isOrganization ? id : undefined);

  if (!isOrganization) return <SellerProfile />;
  if (page.isLoading) return <RouteFallback />;
  if (page.isSuccess) return <Navigate to={{ pathname: `/organizations/${page.data.context_id}/page`, search }} replace />;
  return <SellerProfile />;
};

export default SellerRoute;
