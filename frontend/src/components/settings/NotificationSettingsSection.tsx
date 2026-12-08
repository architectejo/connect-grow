import { useTranslation } from "react-i18next";
import { toast } from "sonner";
import { Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { ErrorState } from "@/components/common";
import {
  useCurrentPushEndpoint,
  useDisablePush,
  useEnablePush,
  useNotificationPreferences,
  usePushDevices,
  useRemovePushDevice,
  useUpdateNotificationPreferences,
  useVapidKey,
} from "@/hooks/use-push";
import { currentPermission, isPushSupported } from "@/lib/push";
import { apiErrorMessage } from "@/lib/errors";
import type { PushNotificationType } from "@/api/types";

function DeviceControl() {
  const { t } = useTranslation();
  const vapid = useVapidKey();
  const current = useCurrentPushEndpoint();
  const enable = useEnablePush();
  const disable = useDisablePush();
  const supported = isPushSupported();
  const denied = supported && currentPermission() === "denied";
  const active = !!current.data;

  let message: string | null = null;
  if (!supported) message = t("pushSettings.device.unsupported");
  else if (denied && !active) message = t("pushSettings.device.denied");
  else if (vapid.data && !vapid.data.enabled && !active) message = t("pushSettings.device.unavailable");

  const toggle = (checked: boolean) => {
    if (checked) {
      if (!vapid.data?.enabled) return;
      enable.mutate(vapid.data.public_key, {
        onSuccess: () => toast.success(t("pushSettings.device.enabledToast")),
        onError: (error) =>
          toast.error(error instanceof Error && error.message === "permission_denied" ? t("pushSettings.device.denied") : apiErrorMessage(error, t("pushSettings.device.failed"))),
      });
    } else {
      disable.mutate(undefined, {
        onSuccess: () => toast.success(t("pushSettings.device.disabledToast")),
        onError: (error) => toast.error(apiErrorMessage(error, t("pushSettings.device.failed"))),
      });
    }
  };

  if (vapid.isLoading) return <Skeleton className="h-10 rounded-xl" />;
  if (vapid.isError) return <ErrorState onRetry={() => void vapid.refetch()} isRetrying={vapid.isFetching} />;

  return (
    <div className="space-y-2">
      <div className="flex items-center gap-3">
        <Switch
          id="push-device"
          checked={active}
          onCheckedChange={toggle}
          disabled={!!message && !active ? true : enable.isPending || disable.isPending}
          aria-describedby={message ? "push-device-msg" : undefined}
        />
        <Label htmlFor="push-device" className="cursor-pointer">
          {active ? t("pushSettings.device.disable") : t("pushSettings.device.enable")}
        </Label>
      </div>
      {message && (
        <p id="push-device-msg" role="status" className="text-sm text-muted-foreground">
          {message}
        </p>
      )}
    </div>
  );
}

function DeviceList() {
  const { t } = useTranslation();
  const devices = usePushDevices();
  const remove = useRemovePushDevice();
  if (devices.isLoading) return <Skeleton className="h-12 rounded-xl" />;
  if (devices.isError) return <ErrorState onRetry={() => void devices.refetch()} isRetrying={devices.isFetching} />;
  const list = devices.data ?? [];
  return (
    <div className="space-y-2">
      <h3 className="text-sm font-semibold">{t("pushSettings.devices.title")}</h3>
      {list.length === 0 ? (
        <p className="text-sm text-muted-foreground">{t("pushSettings.devices.empty")}</p>
      ) : (
        <ul className="space-y-2">
          {list.map((device) => {
            const name = device.user_agent?.slice(0, 60) || t("pushSettings.devices.unknown");
            const last = device.last_used_at ? new Date(device.last_used_at).toLocaleDateString("fr-FR") : t("pushSettings.devices.never");
            return (
              <li key={device.id} className="flex items-center justify-between gap-2 rounded-xl border p-3 text-sm">
                <div className="min-w-0">
                  <p className="truncate font-medium">{name}</p>
                  <p className="text-xs text-muted-foreground">{t("pushSettings.devices.lastUsed", { date: last })}</p>
                </div>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  aria-label={t("pushSettings.devices.remove", { name })}
                  disabled={remove.isPending}
                  onClick={() =>
                    remove.mutate(device.id, {
                      onSuccess: () => toast.success(t("pushSettings.devices.removed")),
                      onError: () => toast.error(t("pushSettings.devices.removeFailed")),
                    })
                  }
                >
                  <Trash2 className="h-4 w-4" aria-hidden="true" />
                </Button>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

function Preferences() {
  const { t } = useTranslation();
  const query = useNotificationPreferences();
  const update = useUpdateNotificationPreferences();
  if (query.isLoading) return <Skeleton className="h-32 rounded-xl" />;
  if (query.isError || !query.data) return <ErrorState onRetry={() => void query.refetch()} isRetrying={query.isFetching} />;

  const onError = (error: unknown) => toast.error(apiErrorMessage(error, t("pushSettings.prefs.saveFailed")));
  const setChannel = (type: PushNotificationType, field: "push_enabled" | "mail_enabled", value: boolean) =>
    update.mutate({ preferences: [{ notification_type: type, [field]: value }] }, { onError });

  return (
    <div className="space-y-4">
      <div>
        <h3 className="mb-2 text-sm font-semibold">{t("pushSettings.prefs.title")}</h3>
        <table className="w-full text-sm">
          <thead>
            <tr className="text-left text-xs text-muted-foreground">
              <th scope="col" className="py-1 font-medium">{t("pushSettings.prefs.type")}</th>
              <th scope="col" className="py-1 font-medium">{t("pushSettings.prefs.push")}</th>
              <th scope="col" className="py-1 font-medium">{t("pushSettings.prefs.mail")}</th>
            </tr>
          </thead>
          <tbody>
            {query.data.preferences.map((pref) => {
              const type = t(`pushSettings.prefs.types.${pref.notification_type}`);
              return (
                <tr key={pref.notification_type} className="border-t">
                  <th scope="row" className="py-2 pr-2 text-left font-normal">{type}</th>
                  <td className="py-2">
                    <Switch
                      checked={pref.push_enabled}
                      aria-label={t("pushSettings.prefs.pushLabel", { type })}
                      disabled={update.isPending}
                      onCheckedChange={(v) => setChannel(pref.notification_type, "push_enabled", v)}
                    />
                  </td>
                  <td className="py-2">
                    <Switch
                      checked={pref.mail_enabled}
                      aria-label={t("pushSettings.prefs.mailLabel", { type })}
                      disabled={update.isPending}
                      onCheckedChange={(v) => setChannel(pref.notification_type, "mail_enabled", v)}
                    />
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <div className="flex items-start gap-3">
        <Switch
          id="digest-enabled"
          checked={query.data.digest_enabled}
          disabled={update.isPending}
          onCheckedChange={(v) => update.mutate({ digest_enabled: v }, { onError })}
        />
        <div>
          <Label htmlFor="digest-enabled" className="cursor-pointer">{t("pushSettings.digest.label")}</Label>
          <p className="text-xs text-muted-foreground">{t("pushSettings.digest.help")}</p>
        </div>
      </div>
    </div>
  );
}

/** Notifications : push sur cet appareil, canaux par type, résumé quotidien (L1-08). */
export function NotificationSettingsSection() {
  const { t } = useTranslation();
  return (
    <section aria-labelledby="notif-settings-title" className="space-y-4 rounded-2xl border bg-card p-5 shadow-soft">
      <h2 id="notif-settings-title" className="text-lg font-bold">{t("pushSettings.title")}</h2>
      <p className="text-sm text-muted-foreground">{t("pushSettings.intro")}</p>
      <DeviceControl />
      <DeviceList />
      <Preferences />
    </section>
  );
}
