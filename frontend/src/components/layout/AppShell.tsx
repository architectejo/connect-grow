import { useRef, type ReactNode } from "react";
import FooterSection from "@/components/landing/FooterSection";
import { LegalReacceptance } from "@/components/legal/LegalReacceptance";
import { useAuth } from "@/contexts/AuthContext";
import { useActiveContext } from "@/contexts/ActiveContextContext";
import { useLegalNotice } from "@/hooks/use-legal";
import { cn } from "@/lib/utils";
import { ContextLostAlertHost } from "./ContextLostAlert";
import Navbar from "./Navbar";

interface AppShellProps {
  children: ReactNode;
  /** Pied de page (masqué par défaut sur les écrans applicatifs comme la messagerie). */
  withFooter?: boolean;
  /** Contenu pleine largeur (hero) : pas de conteneur ni de marge sous la barre. */
  bare?: boolean;
  className?: string;
}

/**
 * Gabarit commun des pages : barre haute fixe, contenu, pied de page.
 * La barre du bas mobile et le bandeau hors ligne sont montés une seule fois dans App.
 * En tête de contenu : profil perdu, puis demande d'accord sur les textes légaux en vigueur (ECA-04b).
 */
export function AppShell({ children, withFooter = true, bare = false, className }: AppShellProps) {
  const { isAuthenticated } = useAuth();
  const { active, lost } = useActiveContext();
  const legalNotice = useLegalNotice();
  const mainRef = useRef<HTMLElement>(null);
  // Le bandeau du profil actif (h-9) agrandit le header fixe : toujours sur mobile, hors profil personnel sur desktop
  const topPadding = isAuthenticated
    ? cn("pt-[calc(5rem+2.25rem)]", active.type === "USER" ? "md:pt-24" : "md:pt-[calc(6rem+2.25rem)]")
    : "pt-20 md:pt-24";
  const notices = (
    <>
      <ContextLostAlertHost />
      {legalNotice && (
        <LegalReacceptance status={legalNotice} onAccepted={() => mainRef.current?.focus({ preventScroll: true })} className="mb-6" />
      )}
    </>
  );
  return (
    <div className="flex min-h-screen flex-col bg-background">
      <Navbar />
      <main
        ref={mainRef}
        id="contenu"
        tabIndex={-1}
        className={cn("flex-1 focus:outline-none", !bare && cn("container pb-12", topPadding), className)}
      >
        {bare && (lost || legalNotice) ? <div className={cn("container", topPadding)}>{notices}</div> : notices}
        {children}
      </main>
      {withFooter && <FooterSection />}
    </div>
  );
}
