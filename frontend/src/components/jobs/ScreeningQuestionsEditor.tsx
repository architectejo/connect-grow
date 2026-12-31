import { useEffect, useRef } from "react";
import { useTranslation } from "react-i18next";
import { ArrowDown, ArrowUp, Plus, Trash2, X } from "lucide-react";
import type { JobOfferFormSettings, ScreeningKind, ScreeningQuestion } from "@/api/types";
import { ScreeningQuestionsList } from "@/components/jobs/ScreeningQuestionsList";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { emptyScreeningQuestion, moveItem, SCREENING_KINDS, withScreeningKind, type ScreeningDraft, type ScreeningError } from "@/lib/recruitment";

const SELECT_CLASS =
  "h-12 w-full rounded-xl border bg-card px-3 text-base outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-60";

interface ScreeningQuestionsEditorProps {
  questions: ScreeningDraft[];
  onChange: (questions: ScreeningDraft[]) => void;
  settings: JobOfferFormSettings["screening"];
  disabled: boolean;
  /** Présent : les questions sont figées, voici celles enregistrées. */
  lockedQuestions?: ScreeningQuestion[];
  /** Erreurs locales par clé de question. */
  errors: Record<string, ScreeningError>;
  serverErrors: string[];
}

/** Questions de présélection d'une offre : ajout, suppression et ordre, entièrement au clavier. */
export function ScreeningQuestionsEditor({ questions, onChange, settings, disabled, lockedQuestions, errors, serverErrors }: ScreeningQuestionsEditorProps) {
  const { t } = useTranslation();
  // Élément à focaliser après le rendu : un bouton déplacé, désactivé ou supprimé ne doit pas perdre le clavier
  const pendingFocus = useRef<string[]>([]);
  useEffect(() => {
    for (const id of pendingFocus.current) {
      const element = document.getElementById(id) as HTMLButtonElement | null;
      if (element && !element.disabled) {
        element.focus();
        break;
      }
    }
    pendingFocus.current = [];
  }, [questions]);

  const heading = (
    <h2 id="screening-editor" className="text-lg font-bold">
      {t("jobs.screening.title")}
    </h2>
  );

  if (lockedQuestions) {
    return (
      <section aria-labelledby="screening-editor" className="space-y-3 rounded-2xl border bg-card p-4">
        {heading}
        <p className="text-sm text-muted-foreground">{t("jobs.screening.locked")}</p>
        {lockedQuestions.length > 0 ? <ScreeningQuestionsList questions={lockedQuestions} /> : <p className="text-sm">{t("jobs.screening.none")}</p>}
      </section>
    );
  }

  const remaining = Math.max(0, settings.max_questions - questions.length);
  const update = (key: string, change: (question: ScreeningDraft) => ScreeningDraft) =>
    onChange(questions.map((q) => (q.key === key ? change(q) : q)));
  const add = () => {
    const question = emptyScreeningQuestion();
    pendingFocus.current = [`${question.key}-text`];
    onChange([...questions, question]);
  };
  const move = (index: number, step: -1 | 1) => {
    const { key } = questions[index];
    pendingFocus.current = step === -1 ? [`${key}-up`, `${key}-down`] : [`${key}-down`, `${key}-up`];
    onChange(moveItem(questions, index, step));
  };
  const remove = (key: string) => {
    pendingFocus.current = ["screening-add"];
    onChange(questions.filter((q) => q.key !== key));
  };

  return (
    <section aria-labelledby="screening-editor" className="space-y-4">
      <div className="space-y-1">
        {heading}
        <p className="text-sm text-muted-foreground">{t("jobs.screening.hint")}</p>
        {settings.guidance_text && <p className="whitespace-pre-line break-words text-sm text-muted-foreground">{settings.guidance_text}</p>}
      </div>

      {questions.map((question, index) => {
        const number = index + 1;
        const error = errors[question.key];
        const errorId = `${question.key}-error`;
        return (
          <fieldset key={question.key} disabled={disabled} className="min-w-0 space-y-3 rounded-2xl border bg-card p-4">
            <legend className="px-1 text-sm font-bold">{t("jobs.screening.legend", { number })}</legend>
            <div className="flex flex-wrap justify-end gap-2">
              <Button id={`${question.key}-up`} type="button" variant="outline" size="icon" disabled={disabled || index === 0} aria-label={t("jobs.screening.moveUp", { number })} onClick={() => move(index, -1)}>
                <ArrowUp aria-hidden />
              </Button>
              <Button id={`${question.key}-down`} type="button" variant="outline" size="icon" disabled={disabled || index === questions.length - 1} aria-label={t("jobs.screening.moveDown", { number })} onClick={() => move(index, 1)}>
                <ArrowDown aria-hidden />
              </Button>
              <Button type="button" variant="outline" size="icon" aria-label={t("jobs.screening.remove", { number })} onClick={() => remove(question.key)}>
                <Trash2 aria-hidden />
              </Button>
            </div>
            <div className="space-y-1.5">
              <Label htmlFor={`${question.key}-text`}>{t("jobs.screening.text")}</Label>
              <Input
                id={`${question.key}-text`}
                value={question.text}
                maxLength={settings.question_max_length}
                aria-invalid={error === "text" ? true : undefined}
                aria-describedby={error ? errorId : undefined}
                onChange={(e) => update(question.key, (q) => ({ ...q, text: e.target.value }))}
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor={`${question.key}-kind`}>{t("jobs.screening.kind")}</Label>
              <select
                id={`${question.key}-kind`}
                className={SELECT_CLASS}
                value={question.kind}
                onChange={(e) => update(question.key, (q) => withScreeningKind(q, e.target.value as ScreeningKind))}
              >
                {SCREENING_KINDS.map((kind) => (
                  <option key={kind} value={kind}>
                    {t(`jobs.screening.kinds.${kind}`)}
                  </option>
                ))}
              </select>
            </div>
            {question.kind === "SINGLE_CHOICE" && (
              <div className="space-y-2" role="group" aria-label={t("jobs.screening.options")}>
                <p className="text-sm font-medium">{t("jobs.screening.options")}</p>
                {question.options.map((option, position) => (
                  <div key={position} className="flex items-center gap-2">
                    <Input
                      className="min-w-0 flex-1"
                      aria-label={t("jobs.screening.option", { number: position + 1 })}
                      aria-describedby={error && error !== "text" ? errorId : undefined}
                      value={option}
                      maxLength={settings.option_max_length}
                      onChange={(e) => update(question.key, (q) => ({ ...q, options: q.options.map((o, i) => (i === position ? e.target.value : o)) }))}
                    />
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon"
                      disabled={disabled || question.options.length <= 2}
                      aria-label={t("jobs.screening.removeOption", { number: position + 1 })}
                      onClick={() => update(question.key, (q) => ({ ...q, options: q.options.filter((_, i) => i !== position) }))}
                    >
                      <X aria-hidden />
                    </Button>
                  </div>
                ))}
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  disabled={disabled || question.options.length >= settings.max_options}
                  onClick={() => update(question.key, (q) => ({ ...q, options: [...q.options, ""] }))}
                >
                  <Plus aria-hidden /> {t("jobs.screening.addOption")}
                </Button>
              </div>
            )}
            <div className="flex items-center gap-2">
              <Checkbox id={`${question.key}-required`} checked={question.required} onCheckedChange={(checked) => update(question.key, (q) => ({ ...q, required: checked === true }))} />
              <Label htmlFor={`${question.key}-required`}>{t("jobs.screening.required")}</Label>
            </div>
            {error && (
              <p id={errorId} role="alert" className="text-sm font-medium text-destructive">
                {t(`jobs.screening.errors.${error}`)}
              </p>
            )}
          </fieldset>
        );
      })}

      {serverErrors.length > 0 && (
        <ul role="alert" className="space-y-1 break-words text-sm font-medium text-destructive">
          {serverErrors.map((message, index) => (
            <li key={index}>{message}</li>
          ))}
        </ul>
      )}
      <div className="flex flex-wrap items-center gap-3">
        <Button id="screening-add" type="button" variant="outline" disabled={disabled || remaining === 0} onClick={add}>
          <Plus aria-hidden /> {t("jobs.screening.add")}
        </Button>
        <p className="text-sm text-muted-foreground">{remaining > 0 ? t("jobs.screening.remaining", { count: remaining }) : t("jobs.screening.limitReached")}</p>
      </div>
    </section>
  );
}
