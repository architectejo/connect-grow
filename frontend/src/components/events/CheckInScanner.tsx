import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { AlertTriangle, Camera, CameraOff, CheckCircle2, Loader2, ShieldX, XCircle } from "lucide-react";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { useCheckIn } from "@/hooks/use-events";
import { classifyCheckIn, cleanScannedToken, describeEventError, type CheckInOutcome } from "@/lib/events";
import { formatDateTime } from "@/lib/format";
import { cn } from "@/lib/utils";

interface BarcodeDetectorLike {
  detect(source: CanvasImageSource): Promise<{ rawValue: string }[]>;
}
type BarcodeDetectorCtor = new (options?: { formats?: string[] }) => BarcodeDetectorLike;

/** Lecture par la caméra seulement si le navigateur sait détecter les QR (sinon : saisie manuelle). */
const barcodeDetector = (): BarcodeDetectorCtor | undefined =>
  typeof window === "undefined" ? undefined : (window as unknown as { BarcodeDetector?: BarcodeDetectorCtor }).BarcodeDetector;

const SCAN_INTERVAL_MS = 400;
/** Un même QR gardé devant la caméra n'est pas renvoyé en boucle. */
const SAME_CODE_PAUSE_MS = 4000;

function Outcome({ outcome }: { outcome: CheckInOutcome }) {
  const { t } = useTranslation();
  const style = {
    accepted: { icon: CheckCircle2, tone: "bg-success/10 text-success" },
    already_used: { icon: AlertTriangle, tone: "bg-sun/20 text-foreground" },
    cancelled: { icon: ShieldX, tone: "bg-destructive/10 text-destructive" },
    invalid: { icon: XCircle, tone: "bg-destructive/10 text-destructive" },
    error: { icon: AlertTriangle, tone: "bg-muted text-foreground" },
  }[outcome.kind];
  const Icon = style.icon;

  return (
    <div role="status" aria-live="assertive" className={cn("flex items-start gap-3 rounded-2xl p-5", style.tone)}>
      <Icon className="mt-0.5 h-8 w-8 shrink-0" aria-hidden />
      <div className="min-w-0 space-y-1">
        <p className="text-lg font-extrabold">{t(`events.scan.result.${outcome.kind}.title`)}</p>
        {outcome.kind === "accepted" && (
          <p className="text-sm text-foreground">{t("events.scan.result.accepted.text", { type: outcome.ticketType, code: outcome.code })}</p>
        )}
        {outcome.kind === "already_used" && (
          <p className="text-sm text-foreground">
            {outcome.firstScannedAt
              ? t("events.scan.result.already_used.text", { date: formatDateTime(outcome.firstScannedAt), code: outcome.code })
              : t("events.scan.result.already_used.textNoDate", { code: outcome.code })}
          </p>
        )}
        {outcome.kind === "cancelled" && <p className="text-sm text-foreground">{t("events.scan.result.cancelled.text", { code: outcome.code })}</p>}
        {outcome.kind === "invalid" && <p className="text-sm text-foreground">{t("events.scan.result.invalid.text")}</p>}
        {outcome.kind === "error" && <p className="text-sm text-foreground">{describeEventError(outcome.error)}</p>}
      </div>
    </div>
  );
}

/**
 * Contrôle d'entrée : caméra (si disponible) ou saisie du code. Le serveur seul décide : le front n'affiche « valide »
 * qu'après `result: "accepted"`. Le contenu du QR n'est jamais conservé, affiché ni journalisé ; seul le dernier résultat reste.
 */
export function CheckInScanner({ eventId }: { eventId: string }) {
  const { t } = useTranslation();
  const checkIn = useCheckIn(eventId);
  const [code, setCode] = useState("");
  const [outcome, setOutcome] = useState<CheckInOutcome | null>(null);
  const [cameraOn, setCameraOn] = useState(false);
  const [cameraError, setCameraError] = useState(false);
  const videoRef = useRef<HTMLVideoElement>(null);
  const busy = useRef(false);
  const last = useRef<{ token: string; at: number } | null>(null);
  const Detector = barcodeDetector();
  const mutateRef = useRef(checkIn.mutate);
  mutateRef.current = checkIn.mutate;

  const verify = useCallback(
    (raw: string) => {
      const token = cleanScannedToken(raw);
      if (!token) {
        setOutcome({ kind: "invalid" });
        return;
      }
      if (busy.current) return;
      busy.current = true;
      mutateRef.current(token, {
        onSuccess: (data) => setOutcome(classifyCheckIn(data)),
        onError: (error) => setOutcome(classifyCheckIn(undefined, error)),
        onSettled: () => {
          busy.current = false;
        },
      });
    },
    [],
  );

  const submitManual = (e: FormEvent) => {
    e.preventDefault();
    verify(code);
    setCode("");
  };

  useEffect(() => {
    if (!cameraOn || !Detector) return;
    let stream: MediaStream | null = null;
    let timer: number | undefined;
    let cancelled = false;
    const detector = new Detector({ formats: ["qr_code"] });

    navigator.mediaDevices
      .getUserMedia({ video: { facingMode: "environment" }, audio: false })
      .then((media) => {
        if (cancelled) {
          media.getTracks().forEach((track) => track.stop());
          return;
        }
        stream = media;
        const video = videoRef.current;
        if (!video) return;
        video.srcObject = media;
        void video.play().catch(() => setCameraError(true));
        timer = window.setInterval(async () => {
          if (busy.current || video.readyState < 2) return;
          try {
            const [found] = await detector.detect(video);
            const value = found?.rawValue;
            if (!value) return;
            const now = Date.now();
            if (last.current && last.current.token === value && now - last.current.at < SAME_CODE_PAUSE_MS) return;
            last.current = { token: value, at: now };
            verify(value);
          } catch {
            // image illisible : on réessaie au prochain passage
          }
        }, SCAN_INTERVAL_MS);
      })
      .catch(() => {
        setCameraError(true);
        setCameraOn(false);
      });

    return () => {
      cancelled = true;
      if (timer) window.clearInterval(timer);
      stream?.getTracks().forEach((track) => track.stop());
      last.current = null;
    };
  }, [cameraOn, Detector, verify]);

  return (
    <div className="space-y-5">
      {Detector && (
        <section aria-labelledby="camera-title" className="space-y-3 rounded-2xl border bg-card p-5 shadow-soft">
          <h2 id="camera-title" className="font-display text-lg font-bold">
            {t("events.scan.cameraTitle")}
          </h2>
          {cameraOn && <video ref={videoRef} muted playsInline aria-label={t("events.scan.cameraLabel")} className="aspect-square w-full max-w-sm rounded-xl bg-black object-cover" />}
          {cameraError && (
            <Alert variant="destructive" role="alert">
              <AlertDescription>{t("events.scan.cameraError")}</AlertDescription>
            </Alert>
          )}
          <Button
            type="button"
            variant={cameraOn ? "outline" : "default"}
            onClick={() => {
              setCameraError(false);
              setCameraOn((v) => !v);
            }}
          >
            {cameraOn ? <CameraOff aria-hidden /> : <Camera aria-hidden />}
            {cameraOn ? t("events.scan.cameraStop") : t("events.scan.cameraStart")}
          </Button>
        </section>
      )}

      <form onSubmit={submitManual} className="space-y-3 rounded-2xl border bg-card p-5 shadow-soft">
        <h2 className="font-display text-lg font-bold">{t("events.scan.manualTitle")}</h2>
        {!Detector && <p className="text-sm text-muted-foreground">{t("events.scan.noCamera")}</p>}
        <div className="space-y-1.5">
          <Label htmlFor="scan-code">{t("events.scan.codeLabel")}</Label>
          <Input
            id="scan-code"
            value={code}
            autoComplete="off"
            autoCapitalize="off"
            spellCheck={false}
            maxLength={200}
            aria-describedby="scan-code-help"
            onChange={(e) => setCode(e.target.value)}
            className="h-12 font-mono"
          />
          <p id="scan-code-help" className="text-xs text-muted-foreground">
            {t("events.scan.codeHelp")}
          </p>
        </div>
        <Button type="submit" className="min-h-12 w-full sm:w-auto" disabled={checkIn.isPending || !code.trim()}>
          {checkIn.isPending && <Loader2 className="animate-spin" aria-hidden />}
          {t("events.scan.verify")}
        </Button>
      </form>

      {checkIn.isPending && !outcome && <p className="text-sm text-muted-foreground">{t("events.scan.checking")}</p>}
      {outcome && <Outcome outcome={outcome} />}
    </div>
  );
}
