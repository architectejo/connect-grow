import { useTranslation } from "react-i18next";
import type { ScreeningQuestion } from "@/api/types";

/** Questions en lecture seule (fiche publique, formulaire figé). Le texte saisi s'affiche toujours en texte brut. */
export function ScreeningQuestionsList({ questions }: { questions: ScreeningQuestion[] }) {
  const { t } = useTranslation();
  return (
    <ol className="list-decimal space-y-3 pl-5 text-sm">
      {questions.map((question) => (
        <li key={question.id} className="space-y-1 break-words">
          <p className="font-medium">{question.text}</p>
          <p className="text-xs text-muted-foreground">
            {t(`jobs.screening.kinds.${question.kind}`)} · {t(question.required ? "jobs.screening.requiredBadge" : "jobs.screening.optionalBadge")}
          </p>
          {question.options.length > 0 && (
            <ul className="list-disc pl-5 text-muted-foreground">
              {question.options.map((option) => (
                <li key={option}>{option}</li>
              ))}
            </ul>
          )}
        </li>
      ))}
    </ol>
  );
}
