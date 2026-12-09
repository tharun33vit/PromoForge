import { Plus, ShoppingCart, Trash2 } from "lucide-react";
import { EmptyState } from "../../components/feedback/StateViews";
import {
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  DataTable,
  TableBody,
  TableHead,
  Td,
  TextInput,
  Th,
} from "../../components/ui";
import { formatMinorCurrency } from "../../lib/utils/format";
import {
  parseMajorDecimalToMinor,
  parsePositiveInt,
  type CartLineDraft,
  type CartLineValidationErrors,
} from "./pricingValidation";

export interface CartEditorSectionProps {
  currency: string;
  lines: CartLineDraft[];
  lineErrors: Record<string, CartLineValidationErrors>;
  cartError?: string;
  disabled?: boolean;
  onAddLine: () => void;
  onRemoveLine: (uiKey: string) => void;
  onUpdateLine: (uiKey: string, patch: Partial<CartLineDraft>) => void;
}

export function CartEditorSection({
  currency,
  lines,
  lineErrors,
  cartError,
  disabled = false,
  onAddLine,
  onRemoveLine,
  onUpdateLine,
}: CartEditorSectionProps) {
  let subtotalMinor = 0;
  let allLinesValidForSubtotal = lines.length > 0;

  for (const line of lines) {
    const qty = parsePositiveInt(line.quantityInput);
    const price = parseMajorDecimalToMinor(line.unitPriceInput);
    if (qty.ok && price.ok) {
      subtotalMinor += qty.value * price.minor;
    } else {
      allLinesValidForSubtotal = false;
    }
  }

  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle>Shopping Cart Editor</CardTitle>
          <CardDescription>
            Construct multi-line carts using integer minor-unit precision before
            submitting to POST /api/v1/pricing/quote.
          </CardDescription>
        </div>

        <Button
          size="sm"
          variant="secondary"
          disabled={disabled}
          onClick={onAddLine}
          leftIcon={<Plus aria-hidden="true" className="h-3.5 w-3.5" />}
        >
          Add Cart Line
        </Button>
      </CardHeader>

      <CardContent className="p-0">
        {cartError ? (
          <div
            role="alert"
            className="border-b border-rose-200 bg-rose-50 px-5 py-2.5 text-xs font-medium text-rose-800"
          >
            {cartError}
          </div>
        ) : null}

        {lines.length === 0 ? (
          <EmptyState
            icon={<ShoppingCart aria-hidden="true" className="h-5 w-5" />}
            title="Your simulated cart is empty"
            description="Add one or more cart lines with SKU, category, quantity, and unit price to compute optimal promotions."
            action={
              <Button
                size="sm"
                variant="primary"
                disabled={disabled}
                onClick={onAddLine}
                leftIcon={<Plus aria-hidden="true" className="h-3.5 w-3.5" />}
              >
                Add Cart Line
              </Button>
            }
          />
        ) : (
          <DataTable>
            <TableHead>
              <tr>
                <Th>Line ID</Th>
                <Th>SKU</Th>
                <Th>Category</Th>
                <Th className="w-24">Quantity</Th>
                <Th className="w-40">Unit Price ({currency})</Th>
                <Th className="text-right">Line Subtotal</Th>
                <Th className="w-12 text-right">Action</Th>
              </tr>
            </TableHead>
            <TableBody>
              {lines.map((line, index) => {
                const errs = lineErrors[line.uiKey] ?? {};
                const parsedQty = parsePositiveInt(line.quantityInput);
                const parsedPrice = parseMajorDecimalToMinor(line.unitPriceInput);
                const lineSubtotal =
                  parsedQty.ok && parsedPrice.ok
                    ? parsedQty.value * parsedPrice.minor
                    : null;

                return (
                  <tr key={line.uiKey} data-testid={`cart-line-${index}`}>
                    <Td className="align-top">
                      <TextInput
                        aria-label={`Line ${index + 1} ID`}
                        value={line.lineId}
                        disabled={disabled}
                        hasError={Boolean(errs.lineId)}
                        onChange={(e) =>
                          onUpdateLine(line.uiKey, { lineId: e.target.value })
                        }
                        className="w-24 font-mono text-xs"
                      />
                      {errs.lineId ? (
                        <p className="mt-1 text-[11px] text-rose-700">
                          {errs.lineId}
                        </p>
                      ) : null}
                    </Td>

                    <Td className="align-top">
                      <TextInput
                        aria-label={`Line ${index + 1} SKU`}
                        value={line.sku}
                        disabled={disabled}
                        placeholder="e.g. SHIRT-01"
                        hasError={Boolean(errs.sku)}
                        onChange={(e) =>
                          onUpdateLine(line.uiKey, { sku: e.target.value })
                        }
                        className="min-w-[120px] font-mono text-xs"
                      />
                      {errs.sku ? (
                        <p className="mt-1 text-[11px] text-rose-700">
                          {errs.sku}
                        </p>
                      ) : null}
                    </Td>

                    <Td className="align-top">
                      <TextInput
                        aria-label={`Line ${index + 1} Category`}
                        value={line.category}
                        disabled={disabled}
                        placeholder="e.g. apparel"
                        hasError={Boolean(errs.category)}
                        onChange={(e) =>
                          onUpdateLine(line.uiKey, { category: e.target.value })
                        }
                        className="min-w-[110px] text-xs"
                      />
                      {errs.category ? (
                        <p className="mt-1 text-[11px] text-rose-700">
                          {errs.category}
                        </p>
                      ) : null}
                    </Td>

                    <Td className="align-top">
                      <TextInput
                        aria-label={`Line ${index + 1} Quantity`}
                        type="number"
                        min={1}
                        step={1}
                        value={line.quantityInput}
                        disabled={disabled}
                        hasError={Boolean(errs.quantity)}
                        onChange={(e) =>
                          onUpdateLine(line.uiKey, {
                            quantityInput: e.target.value,
                          })
                        }
                        className="w-20 tabular-nums text-xs"
                      />
                      {errs.quantity ? (
                        <p className="mt-1 text-[11px] text-rose-700">
                          {errs.quantity}
                        </p>
                      ) : null}
                    </Td>

                    <Td className="align-top">
                      <TextInput
                        aria-label={`Line ${index + 1} Unit Price`}
                        inputMode="decimal"
                        value={line.unitPriceInput}
                        disabled={disabled}
                        placeholder="0.00"
                        hasError={Boolean(errs.unitPrice)}
                        onChange={(e) =>
                          onUpdateLine(line.uiKey, {
                            unitPriceInput: e.target.value,
                          })
                        }
                        className="w-32 tabular-nums text-xs"
                      />
                      {errs.unitPrice ? (
                        <p className="mt-1 text-[11px] text-rose-700">
                          {errs.unitPrice}
                        </p>
                      ) : parsedPrice.ok ? (
                        <p className="mt-1 text-[11px] text-slate-500 tabular-nums">
                          {parsedPrice.minor} minor units
                        </p>
                      ) : null}
                    </Td>

                    <Td className="whitespace-nowrap text-right align-top tabular-nums font-medium text-slate-900">
                      {lineSubtotal !== null
                        ? formatMinorCurrency(lineSubtotal, currency)
                        : "—"}
                    </Td>

                    <Td className="text-right align-top">
                      <Button
                        size="sm"
                        variant="ghost"
                        disabled={disabled}
                        aria-label={`Remove cart line ${line.lineId || index + 1}`}
                        onClick={() => onRemoveLine(line.uiKey)}
                      >
                        <Trash2
                          aria-hidden="true"
                          className="h-3.5 w-3.5 text-rose-600"
                        />
                      </Button>
                    </Td>
                  </tr>
                );
              })}
            </TableBody>
          </DataTable>
        )}
      </CardContent>

      {lines.length > 0 ? (
        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 bg-slate-50/70 px-5 py-3 text-sm">
          <span className="text-xs text-slate-600">
            {lines.length} {lines.length === 1 ? "cart line" : "cart lines"} · Pre-discount
            subtotal
          </span>
          <span className="tabular-nums font-semibold text-slate-900">
            {allLinesValidForSubtotal
              ? formatMinorCurrency(subtotalMinor, currency)
              : "—"}
          </span>
        </div>
      ) : null}
    </Card>
  );
}
