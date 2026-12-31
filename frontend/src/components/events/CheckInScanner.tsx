import { useCallback, useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { AlertTriangle, Camera, CameraOff, CheckCircle2, Clock, Info, Keyboard, Loader2, ScanSearch, ShieldCheck, ShieldX, WifiOff, XCircle } from "lucide-react";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { useCheckIn, useVerifyTicket } from "@/hooks/use-events";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { isNetworkError } from "@/lib/api-errors";
import { httpStatus } from "@/lib/errors";
import { classifyCheckIn, classifyVerification, cleanScannedToken, describeEventError, type CheckInOutcome, type VerificationOutcome } from "@/lib/events";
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
/** Retour tactile, pour contrôler sans regarder : bref si accepté, saccadé sinon. Ignoré si l'appareil ne sait pas. */
const vibrate = (accepted: boolean) => {
  navigator.vibrate?.(accepted ? 100 : [100, 80, 100, 80, 100]);
};

/** Fonds pleins : lisibles au soleil. */
const SOLID = {
  success: "bg-success text-success-foreground",
  sun: "bg-sun text-sun-foreground",
  destructive: "bg-destructive text-destructive-foreground",
  info: "bg-info text-info-foreground",
  neutral: "bg-foreground text-background",
};

/** Résultats affichés : un accès perdu change d'écran, il n'apparaît jamais dans la zone de résultat. */
type ShownOutcome = Exclude<CheckInOutcome, { kind: "access_lost" }> & { uncertain?: boolean };
type ShownVerification = Exclude<VerificationOutcome, { kind: "access_lost" }>;

function ResultCard({ icon: Icon, tone, children }: { icon: typeof CheckCircle2; tone: string; children: ReactNode }) {
  return (
    <div className={cn("flex items-start gap-3 rounded-2xl p-5", tone)}>
      <Icon className="mt-0.5 h-10 w-10 shrink-0" aria-hidden />
      <div className="min-w-0 space-y-1 break-words">{children}</div>
    </div>
  );
}

function Outcome({ outcome }: { outcome: ShownOutcome }) {
  const { t } = useTranslation();
  const style = {
    accepted: { icon: CheckCircle2, tone: SOLID.success },
    already_used: { icon: AlertTriangle, tone: SOLID.sun },
    cancelled: { icon: ShieldX, tone: SOLID.destructive },
    invalid: { icon: XCircle, tone: SOLID.destructive },
    not_open: { icon: Clock, tone: SOLID.neutral },
    feature_off: { icon: AlertTriangle, tone: SOLID.neutral },
    network: { icon: WifiOff, tone: SOLID.neutral },
    error: { icon: AlertTriangle, tone: SOLID.neutral },
  }[outcome.kind];

  return (
    <ResultCard icon={style.icon} tone={style.tone}>
      <p className="text-2xl font-extrabold">{t(`events.scan.result.${outcome.kind}.title`)}</p>
      {outcome.kind === "accepted" && <p className="text-sm">{t("events.scan.result.accepted.text", { type: outcome.ticketType, code: outcome.code })}</p>}
      {outcome.kind === "already_used" && (
        <p className="text-sm">
          {outcome.firstScannedAt
            ? t("events.scan.result.already_used.text", { date: formatDateTime(outcome.firstScannedAt), code: outcome.code })
            : t("events.scan.result.already_used.textNoDate", { code: outcome.code })}
        </p>
      )}
      {outcome.kind === "already_used" && outcome.uncertain && <p className="text-sm font-bold">{t("events.scan.result.already_used.uncertain")}</p>}
      {outcome.kind === "cancelled" && <p className="text-sm">{t("events.scan.result.cancelled.text", { code: outcome.code })}</p>}
      {outcome.kind === "invalid" && <p className="text-sm">{t("events.scan.result.invalid.text")}</p>}
      {outcome.kind === "not_open" && <p className="text-sm">{t("events.scan.result.not_open.text", { date: formatDateTime(outcome.opensAt) })}</p>}
      {outcome.kind === "feature_off" && <p className="text-sm">{t("events.scan.result.feature_off.text")}</p>}
      {outcome.kind === "network" && <p className="text-sm">{t("events.scan.result.network.text")}</p>}
      {outcome.kind === "error" && <p className="text-sm">{describeEventError(outcome.error)}</p>}
    </ResultCard>
  );
}

function VerificationResult({ outcome }: { outcome: ShownVerification }) {
  const { t } = useTranslation();
  const style = {
    authentic: { icon: ScanSearch, tone: SOLID.info },
    used: { icon: AlertTriangle, tone: SOLID.sun },
    cancelled: { icon: ShieldX, tone: SOLID.destructive },
    not_recognized: { icon: XCircle, tone: SOLID.destructive },
    rate_limited: { icon: AlertTriangle, tone: SOLID.neutral },
    feature_off: { icon: AlertTriangle, tone: SOLID.neutral },
    network: { icon: WifiOff, tone: SOLID.neutral },
    error: { icon: AlertTriangle, tone: SOLID.neutral },
  }[outcome.kind];

  return (
    <ResultCard icon={style.icon} tone={style.tone}>
      {(outcome.kind === "authentic" || outcome.kind === "used") && (
        <p className="text-sm font-bold uppercase tracking-wide">{t("events.scan.verification.notEntry")}</p>
      )}
      <p className="text-2xl font-extrabold">{t(`events.scan.verification.${outcome.kind}.title`)}</p>
      {outcome.kind === "authentic" && <p className="text-sm">{t("events.scan.verification.authentic.text", { type: outcome.ticketType })}</p>}
      {outcome.kind === "used" && (
        <p className="text-sm">
          {outcome.usedAt
            ? t("events.scan.verification.used.text", { type: outcome.ticketType, date: formatDateTime(outcome.usedAt) })
            : t("events.scan.verification.used.textNoDate", { type: outcome.ticketType })}
        </p>
      )}
      {outcome.kind === "cancelled" && <p className="text-sm">{t("events.scan.verification.cancelled.text")}</p>}
      {outcome.kind === "not_recognized" && <p className="text-sm">{t("events.scan.verification.not_recognized.text")}</p>}
      {outcome.kind === "rate_limited" && <p className="text-sm">{outcome.message}</p>}
      {outcome.kind === "feature_off" && <p className="text-sm">{t("events.scan.verification.feature_off.text")}</p>}
      {outcome.kind === "network" && <p className="text-sm">{t("events.scan.verification.network.text")}</p>}
      {outcome.kind === "error" && <p className="text-sm">{describeEventError(outcome.error)}</p>}
      {(outcome.kind === "authentic" || outcome.kind === "used" || outcome.kind === "cancelled") && outcome.eventStatus && outcome.eventStatus !== "PUBLISHED" && (
        <p className="flex items-start gap-2 text-sm font-bold">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
          {t(`events.scan.verification.eventWarning.${outcome.eventStatus}`, { defaultValue: t("events.scan.verification.eventWarning.other") })}
        </p>
      )}
    </ResultCard>
  );
}

/**
 * Contrôle d'entrée : caméra (si disponible) ou saisie du code. Le serveur seul décide : le front n'affiche « valide »
 * qu'après `result: "accepted"`. Le contenu du QR n'est jamais conservé, affiché ni journalisé ; seul le dernier résultat reste.
 */
export function CheckInScanner({ eventId, onAccessLost }: { eventId: string; onAccessLost?: (fromValidation: boolean) => void }) {
  const { t } = useTranslation();
  const online = useOnlineStatus();
  const onlineRef = useRef(online);
  onlineRef.current = online;
  const lostRef = useRef(onAccessLost);
  lostRef.current = onAccessLost;
  /** Dernier code resté sans réponse : en mémoire seulement, jamais dans un stockage. */
  const unanswered = useRef<string | null>(null);
  const resultRef = useRef<HTMLDivElement>(null);
  const manual = useRef(false);
  const [manualOpen, setManualOpen] = useState(false);
  const checkIn = useCheckIn(eventId);
  const [code, setCode] = useState("");
  const [outcome, setOutcome] = useState<ShownOutcome | null>(null);
  const [cameraOn, setCameraOn] = useState(false);
  const [cameraError, setCameraError] = useState(false);
  const videoRef = useRef<HTMLVideoElement>(null);
  const busy = useRef(false);
  const last = useRef<{ token: string; at: number } | null>(null);
  const Detector = barcodeDetector();
  const mutateRef = useRef(checkIn.mutate);
  mutateRef.current = checkIn.mutate;
  const verifyTicket = useVerifyTicket(eventId);
  const pending = checkIn.isPending || verifyTicket.isPending;
  const verifyRef = useRef(verifyTicket.mutate);
  verifyRef.current = verifyTicket.mutate;
  const [verification, setVerification] = useState<ShownVerification | null>(null);
  const [blocked, setBlocked] = useState(false);
  const [verifyOnly, setVerifyOnly] = useState(false);
  const verifyOnlyRef = useRef(false);
  verifyOnlyRef.current = verifyOnly;

  const authenticate = useCallback((raw: string) => {
    const token = cleanScannedToken(raw);
    if (!token) {
      setOutcome(null);
      setVerification({ kind: "not_recognized" });
      return;
    }
    if (busy.current) return;
    busy.current = true;
    setOutcome(null);
    const show = (result: VerificationOutcome) => {
      if (result.kind === "access_lost") {
        lostRef.current?.(false);
        return;
      }
      vibrate(result.kind === "authentic");
      setVerification(result);
    };
    verifyRef.current(token, {
      onSuccess: (data) => {
        setBlocked(false);
        show(classifyVerification(data));
      },
      onError: (error) => show(classifyVerification(undefined, error)),
      onSettled: () => {
        busy.current = false;
      },
    });
  }, []);

  const validate = useCallback(
    (raw: string) => {
      const token = cleanScannedToken(raw);
      if (!token) {
        setVerification(null);
        setOutcome({ kind: "invalid" });
        return;
      }
      if (busy.current) return;
      busy.current = true;
      setVerification(null);
      setOutcome(null);
      mutateRef.current(token, {
        onSuccess: (data) => {
          const result = classifyCheckIn(data);
          if (result.kind === "access_lost") return;
          if (unanswered.current === token) unanswered.current = null;
          vibrate(result.kind === "accepted");
          setOutcome(result);
        },
        onError: (error) => {
          const result = classifyCheckIn(undefined, error);
          if (result.kind === "access_lost") {
            lostRef.current?.(true);
            return;
          }
          // Le serveur a pu valider sans que la réponse arrive : le même code reviendrait « déjà utilisé »
          const uncertain = result.kind === "already_used" && unanswered.current === token;
          if (isNetworkError(error) || (httpStatus(error) ?? 0) >= 500) unanswered.current = token;
          vibrate(false);
          setOutcome({ ...result, uncertain });
        },
        onSettled: () => {
          busy.current = false;
        },
      });
    },
    [],
  );

  /** Lecture caméra : valide l'entrée, ou vérifie seulement si l'option est cochée. */
  const verify = useCallback(
    (raw: string) => (verifyOnlyRef.current ? authenticate(raw) : validate(raw)),
    [authenticate, validate],
  );

  const submitManual = (e: FormEvent) => {
    e.preventDefault();
    const token = code;
    setCode("");
    manual.current = true;
    validate(token);
  };

  useEffect(() => {
    if (verification?.kind !== "rate_limited" || !verification.seconds) return;
    setBlocked(true);
    const timer = window.setTimeout(() => setBlocked(false), verification.seconds * 1000);
    return () => window.clearTimeout(timer);
  }, [verification]);

  const verifyManual = () => {
    const token = code;
    setCode("");
    manual.current = true;
    authenticate(token);
  };

  // Après une saisie à la main, le résultat est ramené à l'écran (le clavier l'en avait sorti)
  useEffect(() => {
    if (!manual.current || (!outcome && !verification)) return;
    manual.current = false;
    resultRef.current?.scrollIntoView?.({ block: "nearest" });
  }, [outcome, verification]);

  useEffect(() => {
    if (cameraOn) videoRef.current?.scrollIntoView?.({ block: "start" });
  }, [cameraOn]);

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
          if (!onlineRef.current || busy.current || video.readyState < 2) return;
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

  const manualForm = (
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
      <div className="flex flex-col gap-2 sm:flex-row">
        <Button type="submit" className="min-h-12 w-full sm:w-auto" disabled={!online || pending || !code.trim()}>
          {checkIn.isPending && <Loader2 className="animate-spin" aria-hidden />}
          {t("events.scan.verify")}
        </Button>
        <Button type="button" variant="outline" className="min-h-12 w-full sm:w-auto" disabled={!online || pending || blocked || !code.trim()} onClick={verifyManual}>
          {verifyTicket.isPending ? <Loader2 className="animate-spin" aria-hidden /> : <ShieldCheck aria-hidden />}
          {t("events.scan.verifyTicket")}
        </Button>
      </div>
      <p className="text-xs text-muted-foreground">{t("events.scan.verifyNote")}</p>
    </form>
  );

  // Zone unique, toujours montée et juste sous la vidéo : les boutons ne bougent pas, l'annonce vocale est sûre
  const resultZone = (
    <div ref={resultRef} role="status" aria-live="assertive" className="min-h-28">
      {pending ? (
        <p className="flex items-center gap-2 rounded-2xl border bg-card p-5 text-sm font-semibold">
          <Loader2 className="h-5 w-5 animate-spin" aria-hidden /> {t("events.scan.checking")}
        </p>
      ) : outcome ? (
        <Outcome outcome={outcome} />
      ) : verification ? (
        <VerificationResult outcome={verification} />
      ) : (
        <p className="rounded-2xl border border-dashed p-5 text-sm text-muted-foreground">{t("events.scan.ready")}</p>
      )}
    </div>
  );

  return (
    <div className="space-y-3">
      {Detector && cameraOn && (
        <video
          ref={videoRef}
          muted
          playsInline
          aria-label={t("events.scan.cameraLabel")}
          className="aspect-[4/3] w-full scroll-mt-20 rounded-xl bg-black object-cover sm:aspect-square"
        />
      )}
      {resultZone}
      {Detector && (
        <section aria-labelledby="camera-title" className="space-y-3">
          <h2 id="camera-title" className="sr-only">
            {t("events.scan.cameraTitle")}
          </h2>
          <Button
            type="button"
            className="min-h-12 w-full"
            variant={cameraOn ? "outline" : "default"}
            onClick={() => {
              setCameraError(false);
              setCameraOn((v) => !v);
            }}
          >
            {cameraOn ? <CameraOff aria-hidden /> : <Camera aria-hidden />}
            {cameraOn ? t("events.scan.cameraStop") : t("events.scan.cameraStart")}
          </Button>
          {cameraError && (
            <Alert variant="destructive" role="alert">
              <AlertDescription>{t("events.scan.cameraError")}</AlertDescription>
            </Alert>
          )}
          {verifyOnly && (
            <div role="status" className="flex items-start gap-2 rounded-xl bg-sky-100 p-3 text-sm font-bold text-sky-900 dark:bg-sky-950 dark:text-sky-100">
              <Info className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
              {t("events.scan.verifyModeBanner")}
            </div>
          )}
          <div className="flex min-h-11 items-start gap-2">
            <input
              id="scan-verify-only"
              type="checkbox"
              checked={verifyOnly}
              onChange={(e) => setVerifyOnly(e.target.checked)}
              className="mt-1 h-5 w-5 shrink-0"
            />
            <Label htmlFor="scan-verify-only" className="leading-snug">
              {t("events.scan.verifyOnlyToggle")}
            </Label>
          </div>
        </section>
      )}

      {Detector && !cameraError ? (
        <Collapsible open={manualOpen} onOpenChange={setManualOpen} className="space-y-3">
          <CollapsibleTrigger asChild>
            <Button type="button" variant="outline" className="min-h-12 w-full">
              <Keyboard aria-hidden /> {t("events.scan.manualToggle")}
            </Button>
          </CollapsibleTrigger>
          <CollapsibleContent>{manualForm}</CollapsibleContent>
        </Collapsible>
      ) : (
        manualForm
      )}
    </div>
  );
}
