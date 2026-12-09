import type { InputHTMLAttributes, ReactNode, SelectHTMLAttributes } from "react";
import { cn } from "../../lib/utils/cn";

export interface FormFieldProps {
  id: string;
  label: string;
  hint?: string;
  error?: string | null;
  required?: boolean;
  children: ReactNode;
  className?: string;
}

export function FormField({
  id,
  label,
  hint,
  error,
  required = false,
  children,
  className,
}: FormFieldProps) {
  return (
    <div className={cn("space-y-1.5", className)}>
      <label
        htmlFor={id}
        className="block text-xs font-medium text-slate-700"
      >
        {label}
        {required ? (
          <span aria-hidden="true" className="ml-0.5 text-rose-600">
            *
          </span>
        ) : null}
      </label>
      {children}
      {hint && !error ? (
        <p className="text-[11px] leading-4 text-slate-500">{hint}</p>
      ) : null}
      {error ? (
        <p role="alert" className="text-xs text-rose-700">
          {error}
        </p>
      ) : null}
    </div>
  );
}

export const TextInput = ({
  className,
  hasError = false,
  ...rest
}: InputHTMLAttributes<HTMLInputElement> & { hasError?: boolean }) => (
  <input
    className={cn(
      "block w-full rounded-md border bg-white px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:outline-none focus:ring-2 disabled:bg-slate-50 disabled:text-slate-500",
      hasError
        ? "border-rose-300 focus:border-rose-500 focus:ring-rose-500/20"
        : "border-slate-300 focus:border-blue-600 focus:ring-blue-600/20",
      className
    )}
    {...rest}
  />
);

export const SelectInput = ({
  className,
  hasError = false,
  children,
  ...rest
}: SelectHTMLAttributes<HTMLSelectElement> & { hasError?: boolean }) => (
  <select
    className={cn(
      "block w-full rounded-md border bg-white px-3 py-2 text-sm text-slate-900 focus:outline-none focus:ring-2 disabled:bg-slate-50 disabled:text-slate-500",
      hasError
        ? "border-rose-300 focus:border-rose-500 focus:ring-rose-500/20"
        : "border-slate-300 focus:border-blue-600 focus:ring-blue-600/20",
      className
    )}
    {...rest}
  >
    {children}
  </select>
);
