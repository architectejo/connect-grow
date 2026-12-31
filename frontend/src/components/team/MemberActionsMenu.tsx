import { useRef, type Ref } from "react";
import { Crown, MoreHorizontal, UserCog, UserMinus } from "lucide-react";
import { useTranslation } from "react-i18next";
import type { OrganizationMember, OrganizationRole, Uuid } from "@/api/types";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { memberActions, type TeamAction } from "@/lib/team";

interface MemberActionsMenuProps {
  actorRole: OrganizationRole;
  capabilities: readonly string[];
  target: OrganizationMember;
  /** Appartenances déjà visées par une nomination ouverte : « Proposer comme administrateur principal » y est masqué. */
  openNominationTargets?: ReadonlySet<Uuid>;
  /** Hors ligne : le déclencheur est désactivé (aucune action n'est mise en file). */
  disabled?: boolean;
  /** Reliée au texte « Reconnectez-vous… » quand `disabled` vient d'une coupure réseau. */
  describedBy?: string;
  triggerRef?: Ref<HTMLButtonElement>;
  onAction: (action: TeamAction, member: OrganizationMember) => void;
}

/**
 * Menu `⋯` d'une ligne. Les entrées suivent la matrice rôle de l'acteur / rôle de la cible (`memberActions`) :
 * aucun menu sur sa propre ligne, « Retirer » absent sur un administrateur principal, « Proposer comme administrateur principal »
 * absent si une nomination ouverte vise déjà la personne. Les fenêtres sont montées par la page, hors du menu,
 * pour que le focus revienne au bouton à la fermeture.
 */
export function MemberActionsMenu({ actorRole, capabilities, target, openNominationTargets, disabled, describedBy, triggerRef, onAction }: MemberActionsMenuProps) {
  const { t } = useTranslation();
  // Une action ouvre une fenêtre, qui place son propre focus : le menu ne doit pas le reprendre en se fermant
  const opensDialog = useRef(false);
  const choose = (action: TeamAction) => {
    opensDialog.current = true;
    onAction(action, target);
  };
  const actions = memberActions({ role: actorRole, capabilities }, target, openNominationTargets);
  if (actions.length === 0) return null;
  const hasRemove = actions.includes("remove");
  const regular = actions.filter((action) => action !== "remove");
  const icons = { changeRole: UserCog, nominate: Crown, remove: UserMinus } as const;

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          ref={triggerRef}
          type="button"
          variant="ghost"
          size="icon"
          className="min-h-11 min-w-11"
          disabled={disabled}
          aria-label={t("team.menuLabel", { name: target.display_name })}
          aria-describedby={disabled ? describedBy : undefined}
        >
          <MoreHorizontal aria-hidden />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent
        align="end"
        onCloseAutoFocus={(event) => {
          if (opensDialog.current) event.preventDefault();
          opensDialog.current = false;
        }}
      >
        {regular.map((action) => {
          const Icon = icons[action];
          return (
            <DropdownMenuItem key={action} className="min-h-11 gap-2" onSelect={() => choose(action)}>
              <Icon className="h-4 w-4" aria-hidden />
              {action === "nominate" ? t("team.nominate.menu") : t("team.changeRole")}
            </DropdownMenuItem>
          );
        })}
        {hasRemove && regular.length > 0 && <DropdownMenuSeparator />}
        {hasRemove && (
          <DropdownMenuItem className="min-h-11 gap-2 text-destructive focus:text-destructive" onSelect={() => choose("remove")}>
            <UserMinus className="h-4 w-4" aria-hidden />
            {t("team.remove")}
          </DropdownMenuItem>
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
