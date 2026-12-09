import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { Loader2, Share2 } from "lucide-react";
import { toast } from "sonner";
import type { OrganizationInternal, SocialConnection, SocialOptions, SocialPost, SocialPostStatus } from "@/api/types";
import { AccessDenied, EmptyState, ErrorState, PageHeader } from "@/components/common";
import { OrganizationPage } from "@/components/organizations/OrganizationPage";
import { AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { useConnectSocial, useDisconnectSocial, useRetrySocialPost, useSocialConnection, useSocialPosts, useUpdateSocialOptions } from "@/hooks/use-social";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { socialErrorMessage, validateSocialDraft, type SocialDraft } from "@/lib/social";
import { cn } from "@/lib/utils";

const OPTION_KEYS: (keyof SocialOptions)[] = ["publish_events", "publish_campaigns", "publish_jobs"];
const STATUSES: SocialPostStatus[] = ["PENDING", "SENT", "FAILED"];
const TONE: Record<SocialPostStatus, string> = {
  PENDING: "bg-warning/15 text-foreground",
  SENT: "bg-success/10 text-success",
  FAILED: "bg-destructive/10 text-destructive",
};

const day = (iso?: string | null) => (iso ? new Date(iso).toLocaleString("fr-FR", { dateStyle: "long", timeStyle: "short" }) : "");

function ConnectForm({ orgId, connected, online }: { orgId: string; connected: boolean; online: boolean }) {
  const { t } = useTranslation();
  const connect = useConnectSocial(orgId);
  const [draft, setDraft] = useState<SocialDraft>({ pageId: "", pageName: "", token: "" });
  const [errors, setErrors] = useState<Partial<Record<keyof SocialDraft, string>>>({});
  const [serverError, setServerError] = useState<string>();

  const submit = (e: FormEvent) => {
    e.preventDefault();
    setServerError(undefined);
    const found = validateSocialDraft(draft);
    setErrors(found);
    if (Object.keys(found).length) return;
    connect.mutate(
      { page_id: draft.pageId.trim(), page_name: draft.pageName.trim(), access_token: draft.token.trim() },
      {
        onSuccess: () => {
          setDraft({ pageId: "", pageName: "", token: "" }); // le jeton ne reste jamais en mémoire de l'écran
          toast.success(t("social.form.saved"));
        },
        onError: (err) => setServerError(socialErrorMessage(t, err)),
      },
    );
  };

  const field = (id: keyof SocialDraft, label: string, hint?: string, extra: { type?: string; autoComplete?: string } = {}) => (
    <div className="space-y-1.5">
      <Label htmlFor={`social-${id}`}>{label}</Label>
      <Input
        id={`social-${id}`}
        value={draft[id]}
        type={extra.type}
        autoComplete={extra.autoComplete ?? "off"}
        aria-invalid={!!errors[id]}
        aria-describedby={`social-${id}-help`}
        onChange={(e) => setDraft({ ...draft, [id]: e.target.value })}
      />
      <p id={`social-${id}-help`} className={cn("text-xs", errors[id] ? "font-medium text-destructive" : "text-muted-foreground")}>
        {errors[id] ? t(errors[id]!) : hint}
      </p>
    </div>
  );

  return (
    <form onSubmit={submit} noValidate className="space-y-4 rounded-2xl border bg-card p-5 shadow-soft">
      <h2 className="text-lg font-bold">{connected ? t("social.form.titleReconnect") : t("social.form.title")}</h2>
      {field("pageId", t("social.form.pageId"), t("social.form.pageIdHint"))}
      {field("pageName", t("social.form.pageName"))}
      {field("token", t("social.form.token"), t("social.form.tokenHint"), { type: "password", autoComplete: "new-password" })}
      {serverError && (
        <p role="alert" className="text-sm font-medium text-destructive">
          {serverError}
        </p>
      )}
      <Button type="submit" disabled={!online || connect.isPending}>
        {connect.isPending && <Loader2 className="animate-spin" aria-hidden />}
        {t("social.form.submit")}
      </Button>
    </form>
  );
}

function ConnectionCard({ orgId, data, online }: { orgId: string; data: SocialConnection; online: boolean }) {
  const { t } = useTranslation();
  const update = useUpdateSocialOptions(orgId);
  const disconnect = useDisconnectSocial(orgId);
  const [confirm, setConfirm] = useState(false);
  const [error, setError] = useState<string>();

  const toggle = (key: keyof SocialOptions, value: boolean) => {
    setError(undefined);
    update.mutate({ [key]: value }, { onSuccess: () => toast.success(t("social.options.saved")), onError: (err) => setError(socialErrorMessage(t, err)) });
  };

  return (
    <section aria-labelledby="social-connection" className="space-y-4 rounded-2xl border bg-card p-5 shadow-soft">
      <h2 id="social-connection" className="text-lg font-bold">
        {t("social.connection.title")}
      </h2>
      {data.connected && data.page ? (
        <>
          <p className="text-sm">
            <span className="mr-2 rounded-full bg-success/10 px-2.5 py-0.5 text-xs font-semibold text-success">{t("social.connection.active")}</span>
            {t("social.connection.pageLine", { name: data.page.name, id: data.page.id })}
          </p>
          {data.connected_at && <p className="text-sm text-muted-foreground">{t("social.connection.since", { date: day(data.connected_at) })}</p>}
          <p className="text-xs text-muted-foreground">{t("social.connection.tokenHidden")}</p>
          <fieldset className="space-y-3">
            <legend className="text-sm font-semibold">{t("social.options.title")}</legend>
            {OPTION_KEYS.map((key) => (
              <div key={key} className="flex items-center justify-between gap-3">
                <Label htmlFor={`social-opt-${key}`}>{t(`social.options.${key}`)}</Label>
                <Switch id={`social-opt-${key}`} checked={data.options[key]} disabled={!online || update.isPending} onCheckedChange={(v) => toggle(key, v)} />
              </div>
            ))}
          </fieldset>
          {error && (
            <p role="alert" className="text-sm font-medium text-destructive">
              {error}
            </p>
          )}
          <Button type="button" variant="outline" disabled={!online || disconnect.isPending} onClick={() => setConfirm(true)}>
            {t("social.disconnect.action")}
          </Button>
          <AlertDialog open={confirm} onOpenChange={setConfirm}>
            <AlertDialogContent>
              <AlertDialogHeader>
                <AlertDialogTitle>{t("social.disconnect.title")}</AlertDialogTitle>
                <AlertDialogDescription>{t("social.disconnect.description")}</AlertDialogDescription>
              </AlertDialogHeader>
              <AlertDialogFooter>
                <AlertDialogCancel>{t("common.cancel")}</AlertDialogCancel>
                <AlertDialogAction
                  onClick={() =>
                    disconnect.mutate(undefined, {
                      onSuccess: () => toast.success(t("social.disconnect.done")),
                      onError: (err) => setError(socialErrorMessage(t, err)),
                    })
                  }
                >
                  {t("social.disconnect.confirm")}
                </AlertDialogAction>
              </AlertDialogFooter>
            </AlertDialogContent>
          </AlertDialog>
        </>
      ) : (
        <p className="text-sm text-muted-foreground">{data.status === "DISCONNECTED" ? t("social.connection.disconnected") : t("social.connection.none")}</p>
      )}
    </section>
  );
}

function PostRow({ post, orgId, online }: { post: SocialPost; orgId: string; online: boolean }) {
  const { t } = useTranslation();
  const retry = useRetrySocialPost(orgId);
  const [error, setError] = useState<string>();
  return (
    <li className="space-y-2 rounded-2xl border bg-card p-4 shadow-soft">
      <div className="flex flex-wrap items-center gap-2 text-xs font-semibold">
        <span className={cn("rounded-full px-2.5 py-0.5", TONE[post.status])}>{t(`social.posts.status.${post.status}`)}</span>
        <span className="rounded-full bg-primary/10 px-2.5 py-0.5 text-primary">{t(`social.posts.type.${post.content_type}`)}</span>
        {post.sponsored && <span className="rounded-full bg-muted px-2.5 py-0.5">{t("social.posts.sponsored")}</span>}
      </div>
      <p className="whitespace-pre-line break-words text-sm">{post.message || <span className="text-muted-foreground">{t("social.posts.noMessage")}</span>}</p>
      <p className="text-xs text-muted-foreground">
        {t("social.posts.attempts", { count: post.attempts })} · {post.sent_at ? t("social.posts.sentOn", { date: day(post.sent_at) }) : t("social.posts.createdOn", { date: day(post.created_at) })}
        {post.status === "PENDING" && post.next_attempt_at ? ` · ${t("social.posts.nextAttempt", { date: day(post.next_attempt_at) })}` : ""}
      </p>
      {post.status === "FAILED" && post.error && (
        <p className="text-sm text-destructive">
          <span className="font-semibold">{t("social.posts.errorLabel")} : </span>
          {post.error}
        </p>
      )}
      {error && (
        <p role="alert" className="text-sm font-medium text-destructive">
          {error}
        </p>
      )}
      {post.status === "FAILED" && (
        <Button
          type="button"
          size="sm"
          variant="outline"
          disabled={!online || retry.isPending}
          onClick={() => {
            setError(undefined);
            retry.mutate(post.id, { onSuccess: () => toast.success(t("social.posts.retried")), onError: (err) => setError(socialErrorMessage(t, err)) });
          }}
        >
          {retry.isPending && <Loader2 className="animate-spin" aria-hidden />}
          {t("social.posts.retry")}
        </Button>
      )}
    </li>
  );
}

function PostsSection({ orgId, online }: { orgId: string; online: boolean }) {
  const { t } = useTranslation();
  const [status, setStatus] = useState<SocialPostStatus | "">("");
  const [page, setPage] = useState(1);
  const list = useSocialPosts(orgId, status, page);
  return (
    <section aria-labelledby="social-posts" className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <h2 id="social-posts" className="text-lg font-bold">
          {t("social.posts.title")}
        </h2>
        <div className="space-y-1">
          <Label htmlFor="social-status">{t("social.posts.filterLabel")}</Label>
          <select
            id="social-status"
            value={status}
            onChange={(e) => {
              setStatus(e.target.value as SocialPostStatus | "");
              setPage(1);
            }}
            className="block h-10 rounded-md border border-input bg-background px-3 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            <option value="">{t("social.posts.all")}</option>
            {STATUSES.map((s) => (
              <option key={s} value={s}>
                {t(`social.posts.status.${s}`)}
              </option>
            ))}
          </select>
        </div>
      </div>
      {list.isLoading ? (
        <div className="space-y-3" aria-busy="true">
          {Array.from({ length: 3 }, (_, i) => (
            <Skeleton key={i} className="h-24 rounded-2xl" />
          ))}
        </div>
      ) : list.isError ? (
        <ErrorState description={socialErrorMessage(t, list.error)} onRetry={() => list.refetch()} isRetrying={list.isFetching} />
      ) : (list.data?.results.length ?? 0) === 0 ? (
        <EmptyState icon={Share2} title={t("social.posts.empty")} description={t("social.posts.emptyHint")} />
      ) : (
        <>
          <ul className="space-y-3">{list.data?.results.map((p) => <PostRow key={p.id} post={p} orgId={orgId} online={online} />)}</ul>
          <nav aria-label={t("social.posts.title")} className="flex items-center justify-center gap-3">
            <Button type="button" variant="outline" size="sm" disabled={!list.data?.previous || list.isFetching} onClick={() => setPage((p) => Math.max(1, p - 1))}>
              {t("social.posts.previous")}
            </Button>
            <span className="text-sm text-muted-foreground">{t("social.posts.pageOf", { page })}</span>
            <Button type="button" variant="outline" size="sm" disabled={!list.data?.next || list.isFetching} onClick={() => setPage((p) => p + 1)}>
              {t("social.posts.next")}
            </Button>
          </nav>
        </>
      )}
    </section>
  );
}

function SocialContent({ org }: { org: OrganizationInternal }) {
  const { t } = useTranslation();
  const online = useOnlineStatus();
  const conn = useSocialConnection(org.id);
  return (
    <div className="space-y-6 pb-24">
      <PageHeader title={t("social.title")} description={t("social.description")} />
      {conn.isLoading ? (
        <Skeleton className="h-40 rounded-2xl" aria-busy="true" />
      ) : conn.isError ? (
        <ErrorState description={socialErrorMessage(t, conn.error)} onRetry={() => conn.refetch()} isRetrying={conn.isFetching} />
      ) : (
        conn.data && (
          <>
            <ConnectionCard orgId={org.id} data={conn.data} online={online} />
            <ConnectForm orgId={org.id} connected={conn.data.connected} online={online} />
            <PostsSection orgId={org.id} online={online} />
          </>
        )
      )}
    </div>
  );
}

const OrganizationSocial = () => {
  const { t } = useTranslation();
  return (
    <OrganizationPage section="social">
      {(org) => (org.capabilities.includes("org.edit_profile") ? <SocialContent org={org} /> : <AccessDenied description={t("social.noAccess")} />)}
    </OrganizationPage>
  );
};

export default OrganizationSocial;
