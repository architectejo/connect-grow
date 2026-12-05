import { Suspense, lazy, useCallback, useEffect, useId, useRef, useState, type RefObject } from "react";
import { Loader2 } from "lucide-react";
import { useTranslation } from "react-i18next";
import type { AwaitingConfirmationInvitation, NominationStatus, OrganizationInternal, PrimaryAdminNomination, Uuid } from "@/api/types";
import { Button } from "@/components/ui/button";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { useAwaitingConfirmations } from "@/hooks/use-organization-team";
import { useNominations } from "@/hooks/use-primary-admin-nominations";
import { splitNominations } from "@/lib/nominations";
import { AwaitingInvitationCard } from "./AwaitingInvitationCard";
import { NominationCard } from "./NominationCard";
import type { NominationResponseMode } from "./NominationResponseDialog";

// Les dialogues sont chargés à l'ouverture (réseau faible)
const ConfirmAdminInvitationDialog = lazy(() => import("./ConfirmAdminInvitationDialog").then((m) => ({ default: m.ConfirmAdminInvitationDialog })));
const RejectAdminInvitationDialog = lazy(() => import("./RejectAdminInvitationDialog").then((m) => ({ default: m.RejectAdminInvitationDialog })));
const NominationResponseDialog = lazy(() => import("./NominationResponseDialog").then((m) => ({ default: m.NominationResponseDialog })));
const CancelNominationDialog = lazy(() => import("./CancelNominationDialog").then((m) => ({ default: m.CancelNominationDialog })));

interface TeamPendingActionsProps {
  org: Pick<OrganizationInternal, "id" | "name" | "capabilities">;
  onAnnounce: (message: string) => void;
  /** Cible de focus quand la section disparaît après une action (titre de la liste des membres). */
  onFocusFallback: () => void;
  /** Mon rôle vient de changer (nomination acceptée et aboutie) : la page place le focus sur son `h1`. */
  onRoleChanged?: () => void;
  /** Incrémenté par la page après l'envoi d'une proposition : focus sur le titre « À traiter » dès qu'il est affiché. */
  focusRequest?: number;
  headingRef?: RefObject<HTMLHeadingElement>;
}

type OpenDialog =
  | { kind: "confirm" | "reject"; invitation: AwaitingConfirmationInvitation }
  | { kind: "respond"; mode: NominationResponseMode; nomination: PrimaryAdminNomination }
  | { kind: "cancel"; nomination: PrimaryAdminNomination }
  | null;

const dialogItemId = (dialog: NonNullable<OpenDialog>): Uuid => ("invitation" in dialog ? dialog.invitation.invitation_id : dialog.nomination.nomination_id);

/**
 * Section « À traiter » de l'écran Équipe (spec D2 §4.4), de la plus personnelle à la plus générale :
 * 1. « Une nomination vous concerne » (nominations qui me visent, tous les rôles : accepter, refuser, retirer mon acceptation) ;
 * 2. « Demandes d'accès à confirmer » (seulement avec `org.manage_members`) ;
 * 3. « Nominations en cours » (les autres nominations renvoyées par le serveur : annuler si `can_cancel`).
 * Rendue seulement si elle contient une carte, ou une erreur de chargement (ligne compacte + « Réessayer ») ; rien pendant le
 * chargement (on n'annonce pas une section peut-être vide). Une fenêtre ouverte survit à la disparition de la section.
 */
export function TeamPendingActions({ org, onAnnounce, onFocusFallback, onRoleChanged, focusRequest = 0, headingRef: externalHeadingRef }: TeamPendingActionsProps) {
  const { t } = useTranslation();
  const online = useOnlineStatus();
  const canManage = org.capabilities.includes("org.manage_members");
  const awaitingQuery = useAwaitingConfirmations(org.id, canManage);
  const nominationsQuery = useNominations(org.id);
  const [dialog, setDialog] = useState<OpenDialog>(null);
  const internalHeadingRef = useRef<HTMLHeadingElement>(null);
  const headingRef = externalHeadingRef ?? internalHeadingRef;
  const triggers = useRef(new Map<Uuid, HTMLButtonElement | null>());
  const cardHeadings = useRef(new Map<Uuid, HTMLHeadingElement | null>());
  const handledFocus = useRef(0);
  const headingId = useId();
  const forMeId = useId();
  const toConfirmId = useId();
  const othersId = useId();
  const offlineId = useId();

  const invitations = canManage ? (awaitingQuery.data?.invitations ?? []) : [];
  const { forMe, others } = splitNominations(nominationsQuery.data?.nominations ?? []);
  const cardCount = forMe.length + invitations.length + others.length;
  const awaitingFailed = canManage && awaitingQuery.isError && invitations.length === 0;
  const nominationsFailed = nominationsQuery.isError && forMe.length + others.length === 0;
  const failed = awaitingFailed || nominationsFailed;
  const visible = cardCount > 0 || failed;

  // Proposition envoyée depuis la liste des membres : le titre reçoit le focus dès que la section existe
  useEffect(() => {
    if (focusRequest > handledFocus.current && visible && headingRef.current) {
      handledFocus.current = focusRequest;
      // Après le retour du focus au bouton ⋯ (programmé à la fermeture du dialogue) : le titre l'emporte
      requestAnimationFrame(() => headingRef.current?.focus());
    }
  }, [focusRequest, visible, headingRef]);

  const close = useCallback(() => {
    const id = dialog ? dialogItemId(dialog) : undefined;
    setDialog(null);
    if (!id) return;
    requestAnimationFrame(() => {
      // La carte a pu disparaître pendant que la fenêtre était ouverte (rechargement) : jamais de focus perdu sur la page
      const trigger = triggers.current.get(id);
      if (trigger?.isConnected) trigger.focus();
      else if (headingRef.current?.isConnected) headingRef.current.focus();
      else onFocusFallback();
    });
  }, [dialog, headingRef, onFocusFallback]);

  const done = useCallback(
    (status?: NominationStatus) => {
      const current = dialog;
      setDialog(null);
      if (status === "COMPLETED" && onRoleChanged) {
        // Je suis maintenant Administrateur principal : le menu de la page change, focus sur son titre
        requestAnimationFrame(() => onRoleChanged());
        return;
      }
      if (status === "PENDING_REVIEW" && current && "nomination" in current) {
        // La carte reste et passe en « en cours de vérification » : focus sur son titre
        const id = current.nomination.nomination_id;
        requestAnimationFrame(() => cardHeadings.current.get(id)?.focus());
        return;
      }
      // La carte déclencheuse disparaît : titre « À traiter » s'il reste des cartes, sinon la liste des membres
      const remaining = cardCount - 1;
      requestAnimationFrame(() => {
        if (remaining > 0 && headingRef.current?.isConnected) headingRef.current.focus();
        else onFocusFallback();
      });
    },
    [dialog, cardCount, onFocusFallback, onRoleChanged, headingRef],
  );

  const setTrigger = (id: Uuid) => (node: HTMLButtonElement | null) => {
    if (node) triggers.current.set(id, node);
    else triggers.current.delete(id);
  };
  const setCardHeading = (id: Uuid) => (node: HTMLHeadingElement | null) => {
    if (node) cardHeadings.current.set(id, node);
    else cardHeadings.current.delete(id);
  };
  const respond = (mode: NominationResponseMode) => (nomination: PrimaryAdminNomination) => setDialog({ kind: "respond", mode, nomination });
  const nominationCard = (nomination: PrimaryAdminNomination, variant: "target" | "manager") => (
    <NominationCard
      key={nomination.nomination_id}
      nomination={nomination}
      variant={variant}
      orgName={org.name}
      online={online}
      offlineHintId={offlineId}
      actionRef={setTrigger(nomination.nomination_id)}
      headingRef={setCardHeading(nomination.nomination_id)}
      onAccept={respond("accept")}
      onDecline={respond("decline")}
      onWithdraw={respond("withdraw")}
      onCancel={(item) => setDialog({ kind: "cancel", nomination: item })}
    />
  );
  const loadMore = (query: typeof nominationsQuery | typeof awaitingQuery) =>
    query.hasNextPage && (
      <Button type="button" variant="outline" className="min-h-11" disabled={query.isFetchingNextPage || !online} onClick={() => void query.fetchNextPage()}>
        {query.isFetchingNextPage && <Loader2 className="animate-spin" aria-hidden />}
        {t("team.pending.loadMore")}
      </Button>
    );
  const retrying = (awaitingFailed && awaitingQuery.isFetching) || (nominationsFailed && nominationsQuery.isFetching);

  // Les fenêtres sont rendues hors de la section : un rechargement qui la vide ne les démonte pas à l'insu de la personne
  // (elle garde le message et les ferme elle-même ; aucune ancienne fenêtre ne se rouvre plus tard)
  const section = visible && (
    <section aria-labelledby={headingId} className="mb-6 space-y-3">
      <h2 id={headingId} ref={headingRef} tabIndex={-1} className="font-display text-lg font-bold outline-none">
        {t("team.pending.title")}
      </h2>
      {!online && cardCount > 0 && (
        <p id={offlineId} className="text-xs text-muted-foreground">
          {t("common.offlineAction")}
        </p>
      )}

      {forMe.length > 0 && (
        <div className="space-y-3">
          <h3 id={forMeId} className="text-base font-semibold">
            {t("team.pending.forMe")}
          </h3>
          <ul className="space-y-3" aria-labelledby={forMeId}>
            {forMe.map((nomination) => nominationCard(nomination, "target"))}
          </ul>
        </div>
      )}

      {invitations.length > 0 && (
        <div className="space-y-3">
          <h3 id={toConfirmId} className="text-base font-semibold">
            {t("team.pending.toConfirm")}
          </h3>
          <ul className="space-y-3" aria-labelledby={toConfirmId}>
            {invitations.map((invitation) => (
              <AwaitingInvitationCard
                key={invitation.invitation_id}
                invitation={invitation}
                online={online}
                offlineHintId={offlineId}
                confirmRef={setTrigger(invitation.invitation_id)}
                onConfirm={(item) => setDialog({ kind: "confirm", invitation: item })}
                onReject={(item) => setDialog({ kind: "reject", invitation: item })}
              />
            ))}
          </ul>
          {loadMore(awaitingQuery)}
        </div>
      )}

      {others.length > 0 && (
        <div className="space-y-3">
          <h3 id={othersId} className="text-base font-semibold">
            {t("team.pending.nominations")}
          </h3>
          <ul className="space-y-3" aria-labelledby={othersId}>
            {others.map((nomination) => nominationCard(nomination, "manager"))}
          </ul>
        </div>
      )}
      {forMe.length + others.length > 0 && loadMore(nominationsQuery)}

      {failed && (
        <div className="flex flex-wrap items-center gap-3 rounded-2xl border bg-card p-3 text-sm">
          <p className="flex-1">{t("team.pending.loadError")}</p>
          <Button
            type="button"
            variant="outline"
            className="min-h-11"
            disabled={retrying}
            onClick={() => {
              if (awaitingFailed) void awaitingQuery.refetch();
              if (nominationsFailed) void nominationsQuery.refetch();
            }}
          >
            {retrying && <Loader2 className="animate-spin" aria-hidden />}
            {t("common.retry")}
          </Button>
        </div>
      )}
    </section>
  );

  return (
    <>
      {section}
      <Suspense fallback={null}>
        {dialog?.kind === "confirm" && (
          <ConfirmAdminInvitationDialog
            orgId={org.id}
            orgName={org.name}
            invitation={dialog.invitation}
            online={online}
            onClose={close}
            onDone={() => done()}
            onAnnounce={onAnnounce}
          />
        )}
        {dialog?.kind === "reject" && (
          <RejectAdminInvitationDialog orgId={org.id} invitation={dialog.invitation} online={online} onClose={close} onDone={() => done()} onAnnounce={onAnnounce} />
        )}
        {dialog?.kind === "respond" && (
          <NominationResponseDialog
            mode={dialog.mode}
            orgId={org.id}
            orgName={org.name}
            nomination={dialog.nomination}
            online={online}
            onClose={close}
            onDone={done}
            onAnnounce={onAnnounce}
          />
        )}
        {dialog?.kind === "cancel" && (
          <CancelNominationDialog orgId={org.id} nomination={dialog.nomination} online={online} onClose={close} onDone={() => done()} onAnnounce={onAnnounce} />
        )}
      </Suspense>
    </>
  );
}
