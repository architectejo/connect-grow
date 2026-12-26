import type { ReactNode } from "react";
import { useId } from "react";
import { cn } from "@/lib/utils";

interface Option {
  value: string;
  label: ReactNode;
  hint?: ReactNode;
  disabled?: boolean;
  /** Explication d'une option désactivée. */
  describedBy?: string;
}

interface ChoicesProps {
  legend: string;
  options: Option[];
  value: string;
  onChange: (value: string) => void;
  disabled?: boolean;
}

/** Choix exclusif en grandes cibles tactiles : boutons radio natifs (clavier et lecteurs d'écran). */
export function Choices({ legend, options, value, onChange, disabled }: ChoicesProps) {
  const name = useId();
  return (
    <fieldset disabled={disabled}>
      <legend className="mb-2 text-sm font-semibold">{legend}</legend>
      <div className="grid gap-2 sm:grid-cols-2">
        {options.map((option) => (
          <label
            key={option.value}
            className={cn(
              "flex min-h-12 cursor-pointer items-center gap-3 rounded-xl border bg-card px-3 py-2.5 text-sm",
              value === option.value && "border-primary bg-primary/5",
              option.disabled && "cursor-not-allowed opacity-60",
            )}
          >
            <input
              type="radio"
              name={name}
              value={option.value}
              checked={value === option.value}
              disabled={option.disabled}
              aria-describedby={option.describedBy}
              onChange={() => onChange(option.value)}
              className="h-4 w-4 shrink-0 accent-primary"
            />
            <span className="min-w-0 flex-1">
              <span className="block font-semibold">{option.label}</span>
              {option.hint && <span className="block text-xs text-muted-foreground">{option.hint}</span>}
            </span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}
