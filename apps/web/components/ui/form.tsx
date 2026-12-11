"use client";
import * as React from "react";
import { formCopy } from "@/lib/strings/forms";
import { withSubmittingForm } from "@/lib/form-submission";
export const FieldErrors = React.createContext<Record<string, string>>({});
export function Form({
  onSubmit,
  children,
  showApiErrors = true,
  ...props
}: React.FormHTMLAttributes<HTMLFormElement> & { showApiErrors?: boolean }) {
  const ref = React.useRef<HTMLFormElement>(null);
  const submitting = React.useRef(false);
  const [pending, setPending] = React.useState(false);
  const [errors, setErrors] = React.useState<Record<string, string>>({});
  const [summary, setSummary] = React.useState("");
  React.useEffect(() => {
    const form = ref.current;
    const receive = (event: Event) => {
      const next = (event as CustomEvent<Record<string, string>>).detail;
      setErrors(next);
      setSummary(formCopy.review);
      const control = Array.from(form?.elements ?? []).find(
        (el) =>
          el instanceof HTMLElement && next[el.getAttribute("name") || el.id],
      );
      if (control instanceof HTMLElement) control.focus();
    };
    const receiveError = (event: Event) => {
      if (showApiErrors) setSummary((event as CustomEvent<string>).detail);
    };
    form?.addEventListener("safarios-field-errors", receive);
    form?.addEventListener("safarios-form-error", receiveError);
    return () => {
      form?.removeEventListener("safarios-field-errors", receive);
      form?.removeEventListener("safarios-form-error", receiveError);
    };
  }, [showApiErrors]);
  return (
    <FieldErrors.Provider value={errors}>
      <form
        {...props}
        ref={ref}
        noValidate
        aria-busy={pending || undefined}
        onInput={(event) => {
          props.onInput?.(event);
          const control = event.target as HTMLInputElement;
          if (
            summary === formCopy.review &&
            !Object.keys(errors).some(
              (key) => key !== (control.name || control.id),
            )
          )
            setSummary("");
          setErrors((previous) => {
            const next = { ...previous };
            delete next[control.name || control.id];
            return next;
          });
        }}
        onSubmit={(event) => {
          if (event.defaultPrevented) return;
          event.preventDefault();
          if (submitting.current) return;
          const next: Record<string, string> = {};
          for (const item of Array.from(event.currentTarget.elements)) {
            if (
              !(
                item instanceof HTMLInputElement ||
                item instanceof HTMLSelectElement ||
                item instanceof HTMLTextAreaElement
              ) ||
              item.disabled ||
              !item.willValidate
            )
              continue;
            const v = item.validity;
            if (!v.valid)
              next[item.name || item.id] = v.valueMissing
                ? formCopy.required
                : v.typeMismatch
                  ? formCopy.email
                  : v.tooShort
                    ? formCopy.short((item as HTMLInputElement).minLength)
                    : v.tooLong
                      ? formCopy.long((item as HTMLInputElement).maxLength)
                      : v.customError
                        ? item.validationMessage
                        : v.rangeOverflow || v.rangeUnderflow
                          ? formCopy.range
                          : formCopy.invalid;
          }
          setErrors(next);
          setSummary("");
          if (Object.keys(next).length) {
            event.currentTarget.dispatchEvent(
              new CustomEvent("safarios-field-errors", { detail: next }),
            );
            return;
          }
          submitting.current = true;
          setPending(true);
          const finish = () => {
            submitting.current = false;
            setPending(false);
          };
          try {
            const result = withSubmittingForm(event.currentTarget, () =>
              onSubmit?.(event),
            );
            Promise.resolve(result)
              .catch((error) =>
                setSummary(
                  error instanceof Error ? error.message : formCopy.failed,
                ),
              )
              .finally(finish);
          } catch (error) {
            setSummary(
              error instanceof Error ? error.message : formCopy.failed,
            );
            finish();
          }
        }}
      >
        {children}
        {summary && (
          <p role="alert" className="dangerText">
            {summary}
          </p>
        )}
      </form>
    </FieldErrors.Provider>
  );
}
