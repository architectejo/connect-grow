import { NavLink } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { cn } from "@/lib/utils";

export function BackofficeNav() {
  const { t } = useTranslation();
  const cls = ({ isActive }: { isActive: boolean }) =>
    cn("rounded-full px-4 py-1.5 text-sm font-medium", isActive ? "bg-primary text-primary-foreground" : "bg-muted");
  return (
    <nav aria-label={t("backoffice.navAria")} className="flex gap-2">
      <NavLink to="/admin/features" className={cls}>{t("backoffice.nav.features")}</NavLink>
      <NavLink to="/admin/finance" className={cls}>{t("backoffice.nav.finance")}</NavLink>
    </nav>
  );
}
