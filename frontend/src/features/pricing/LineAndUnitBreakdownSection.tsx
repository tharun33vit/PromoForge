import { Fragment, useState } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";
import {
  Badge,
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
  Th,
} from "../../components/ui";
import { formatMinorCurrency } from "../../lib/utils/format";
import type { AppliedPromotion, LinePricingBreakdown } from "../../types/api";

export interface LineAndUnitBreakdownSectionProps {
  currency: string;
  lines: LinePricingBreakdown[];
  applied: AppliedPromotion[];
  categoryByLineId: Record<string, string>;
}

export function LineAndUnitBreakdownSection({
  currency,
  lines,
  applied,
  categoryByLineId,
}: LineAndUnitBreakdownSectionProps) {
  const [expandedLines, setExpandedLines] = useState<Record<string, boolean>>({});

  const rulesByUnitId = new Map<string, string[]>();
  for (const app of applied) {
    for (const unitId of app.units) {
      const list = rulesByUnitId.get(unitId) ?? [];
      if (!list.includes(app.rule)) {
        list.push(app.rule);
      }
      rulesByUnitId.set(unitId, list);
    }
  }

  const hasAnyUnits = lines.some((l) => l.unit_allocations.length > 0);
  const allExpanded =
    hasAnyUnits && lines.every((l) => l.unit_allocations.length === 0 || expandedLines[l.line_id]);

  const toggleLine = (lineId: string) => {
    setExpandedLines((prev) => ({ ...prev, [lineId]: !prev[lineId] }));
  };

  const toggleAll = () => {
    if (allExpanded) {
      setExpandedLines({});
    } else {
      const next: Record<string, boolean> = {};
      for (const l of lines) {
        if (l.unit_allocations.length > 0) {
          next[l.line_id] = true;
        }
      }
      setExpandedLines(next);
    }
  };

  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle>Line-Level Financial Allocation Breakdown</CardTitle>
          <CardDescription>
            Direct item/bundle discounts and largest-remainder allocated order
            discounts computed by the backend. Expand any line to inspect
            unit-level return-safe allocations.
          </CardDescription>
        </div>

        {hasAnyUnits ? (
          <Button size="sm" variant="secondary" onClick={toggleAll}>
            {allExpanded ? "Collapse All Units" : "Inspect All Units"}
          </Button>
        ) : null}
      </CardHeader>

      <CardContent className="p-0">
        {lines.length === 0 ? (
          <p className="px-5 py-6 text-sm text-slate-500">
            No cart lines in this quote.
          </p>
        ) : (
          <DataTable>
            <TableHead>
              <tr>
                <Th className="w-10">Units</Th>
                <Th>Line</Th>
                <Th>SKU / Category</Th>
                <Th className="text-right">Qty</Th>
                <Th className="text-right">Unit Price</Th>
                <Th className="text-right">Original</Th>
                <Th className="text-right">Direct Disc.</Th>
                <Th className="text-right">Order Alloc.</Th>
                <Th className="text-right">Final Line</Th>
                <Th>Attributed Rules</Th>
              </tr>
            </TableHead>
            <TableBody>
              {lines.map((line) => {
                const category = categoryByLineId[line.line_id];
                const isExpanded = Boolean(expandedLines[line.line_id]);
                const attributed = new Set<string>();
                for (const unit of line.unit_allocations) {
                  for (const ruleId of rulesByUnitId.get(unit.unit_id) ?? []) {
                    attributed.add(ruleId);
                  }
                }

                return (
                  <Fragment key={line.line_id}>
                    <tr className="hover:bg-slate-50/80">
                      <Td>
                        {line.unit_allocations.length > 0 ? (
                          <button
                            type="button"
                            onClick={() => toggleLine(line.line_id)}
                            aria-expanded={isExpanded}
                            aria-label={`Inspect unit allocations for line ${line.line_id}`}
                            className="inline-flex items-center justify-center rounded border border-slate-200 bg-white p-1 text-slate-600 hover:bg-slate-100"
                          >
                            {isExpanded ? (
                              <ChevronDown aria-hidden="true" className="h-3.5 w-3.5" />
                            ) : (
                              <ChevronRight aria-hidden="true" className="h-3.5 w-3.5" />
                            )}
                          </button>
                        ) : (
                          <span className="text-xs text-slate-300">—</span>
                        )}
                      </Td>
                      <Td className="font-mono text-xs font-semibold text-slate-900">
                        {line.line_id}
                      </Td>
                      <Td>
                        <div className="font-mono text-xs font-medium text-slate-900">
                          {line.sku}
                        </div>
                        {category ? (
                          <div className="text-[11px] text-slate-500">
                            {category}
                          </div>
                        ) : null}
                      </Td>
                      <Td className="text-right tabular-nums text-xs">
                        {line.quantity}
                      </Td>
                      <Td className="whitespace-nowrap text-right tabular-nums text-xs">
                        {formatMinorCurrency(line.unit_price_minor, currency)}
                      </Td>
                      <Td className="whitespace-nowrap text-right tabular-nums text-xs">
                        {formatMinorCurrency(line.original_minor, currency)}
                      </Td>
                      <Td className="whitespace-nowrap text-right tabular-nums text-xs text-emerald-700">
                        −{formatMinorCurrency(line.direct_discount_minor, currency)}
                      </Td>
                      <Td className="whitespace-nowrap text-right tabular-nums text-xs text-blue-700">
                        −
                        {formatMinorCurrency(
                          line.allocated_order_discount_minor,
                          currency
                        )}
                      </Td>
                      <Td className="whitespace-nowrap text-right tabular-nums text-xs font-semibold text-slate-900">
                        {formatMinorCurrency(line.final_minor, currency)}
                      </Td>
                      <Td>
                        {attributed.size > 0 ? (
                          <div className="flex flex-wrap gap-1">
                            {Array.from(attributed).map((ruleId) => (
                              <Badge
                                key={ruleId}
                                tone="info"
                                className="font-mono text-[11px]"
                              >
                                {ruleId}
                              </Badge>
                            ))}
                          </div>
                        ) : line.allocated_order_discount_minor > 0 ? (
                          <Badge tone="neutral" className="text-[11px]">
                            Order-level share
                          </Badge>
                        ) : (
                          <span className="text-xs text-slate-400">None</span>
                        )}
                      </Td>
                    </tr>

                    {isExpanded && line.unit_allocations.length > 0 ? (
                      <tr
                        data-testid={`unit-allocations-${line.line_id}`}
                        className="bg-slate-50/90"
                      >
                        <td colSpan={10} className="px-6 py-3.5">
                          <div className="space-y-2">
                            <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                              Unit Allocation Inspector · Line {line.line_id} (
                              {line.unit_allocations.length}{" "}
                              {line.unit_allocations.length === 1
                                ? "unit"
                                : "units"}
                              )
                            </p>
                            <div className="overflow-x-auto rounded-md border border-slate-200 bg-white">
                              <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
                                <thead className="bg-slate-50 text-[11px] uppercase tracking-wide text-slate-500">
                                  <tr>
                                    <th className="px-3 py-2 font-medium">
                                      Unit ID
                                    </th>
                                    <th className="px-3 py-2 text-right font-medium">
                                      Original
                                    </th>
                                    <th className="px-3 py-2 text-right font-medium">
                                      Direct Disc.
                                    </th>
                                    <th className="px-3 py-2 text-right font-medium">
                                      Order Alloc.
                                    </th>
                                    <th className="px-3 py-2 text-right font-medium">
                                      Paid Amount
                                    </th>
                                    <th className="px-3 py-2 font-medium">
                                      Attributed Promotions
                                    </th>
                                  </tr>
                                </thead>
                                <tbody className="divide-y divide-slate-100">
                                  {line.unit_allocations.map((unit) => {
                                    const unitRules =
                                      rulesByUnitId.get(unit.unit_id) ?? [];
                                    return (
                                      <tr key={unit.unit_id}>
                                        <td className="px-3 py-2 font-mono text-[11px] text-slate-900">
                                          {unit.unit_id}
                                        </td>
                                        <td className="px-3 py-2 text-right tabular-nums text-slate-700">
                                          {formatMinorCurrency(
                                            unit.original_minor,
                                            currency
                                          )}
                                        </td>
                                        <td className="px-3 py-2 text-right tabular-nums text-emerald-700">
                                          −
                                          {formatMinorCurrency(
                                            unit.direct_discount_minor,
                                            currency
                                          )}
                                        </td>
                                        <td className="px-3 py-2 text-right tabular-nums text-blue-700">
                                          −
                                          {formatMinorCurrency(
                                            unit.allocated_order_discount_minor,
                                            currency
                                          )}
                                        </td>
                                        <td className="px-3 py-2 text-right tabular-nums font-semibold text-slate-900">
                                          {formatMinorCurrency(
                                            unit.paid_minor,
                                            currency
                                          )}
                                        </td>
                                        <td className="px-3 py-2">
                                          {unitRules.length > 0 ? (
                                            <div className="flex flex-wrap gap-1">
                                              {unitRules.map((r) => (
                                                <Badge
                                                  key={r}
                                                  tone="info"
                                                  className="font-mono text-[10px]"
                                                >
                                                  {r}
                                                </Badge>
                                              ))}
                                            </div>
                                          ) : (
                                            <span className="text-slate-400">
                                              None
                                            </span>
                                          )}
                                        </td>
                                      </tr>
                                    );
                                  })}
                                </tbody>
                              </table>
                            </div>
                          </div>
                        </td>
                      </tr>
                    ) : null}
                  </Fragment>
                );
              })}
            </TableBody>
          </DataTable>
        )}
      </CardContent>
    </Card>
  );
}
