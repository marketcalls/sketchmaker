import { useCallback, useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { Loader2 } from 'lucide-react';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Button } from '@/components/ui/button';
import { formatUsd } from '@/stores/pricingStore';
import { errorCode, errorQuote, newIdempotencyKey, type Quote } from '@/api/characters';
import { toActionError, type ActionErrorInfo } from '../lib';

interface StoryQuoteDialogProps {
  onClose: () => void;
  title: string;
  // What will happen, in one sentence.
  description: string;
  confirmLabel: string;
  // Prefix of the idempotency key made for this confirm.
  keyPrefix: string;
  loadQuote: () => Promise<Quote>;
  // Runs the step with the confirmed estimate. The dialog stays open with
  // the error when it throws.
  onConfirm: (quote: Quote, idempotencyKey: string) => Promise<void>;
  // The step has work to do even with nothing to bill (joining renders on
  // this machine), so an empty estimate is not "nothing to make".
  localWork?: boolean;
}

// Units as a plain number: whole counts as is, fractions to three places.
const unitCount = (n: number) => (Number.isInteger(n) ? String(n) : String(Math.round(n * 1000) / 1000));

/**
 * The server estimate line by line, and a confirm that sends exactly that
 * total. Mounted only while open (a fresh quote and key each
 * time).
 */
export function StoryQuoteDialog({
  onClose, title, description, confirmLabel, keyPrefix, loadQuote, onConfirm, localWork = false,
}: StoryQuoteDialogProps) {
  const [quote, setQuote] = useState<Quote | null>(null);
  const [loading, setLoading] = useState(true);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<ActionErrorInfo | null>(null);
  const [idempotencyKey] = useState(() => newIdempotencyKey(keyPrefix));
  // Set synchronously, so a fast double click cannot send the step twice.
  const submitting = useRef(false);
  const loader = useRef(loadQuote);

  const fetchQuote = useCallback(() => {
    let live = true;
    loader.current()
      .then((q) => {
        if (live) setQuote(q);
      })
      .catch((err) => {
        if (live) setError(toActionError(err, 'This step could not be priced. Please try again.'));
      })
      .finally(() => {
        if (live) setLoading(false);
      });
    return () => {
      live = false;
    };
  }, []);

  useEffect(() => fetchQuote(), [fetchQuote]);

  const total = quote?.estimated_usd ?? 0;
  const nothingToDo = !localWork && !!quote && total <= 0 && quote.breakdown.length === 0;

  const confirm = async () => {
    if (!quote || submitting.current) return;
    submitting.current = true;
    setRunning(true);
    setError(null);
    try {
      await onConfirm(quote, idempotencyKey);
      onClose();
    } catch (err) {
      if (errorCode(err) === 'price_changed') {
        // Nothing started: show the new estimate and let the user confirm again.
        const fresh = errorQuote(err);
        if (fresh) {
          setQuote(fresh);
        } else {
          setQuote(null);
          setLoading(true);
          fetchQuote();
        }
        setError({ message: 'The estimate changed since it was made. Check the new total and confirm again.' });
      } else {
        setError(toActionError(err, 'This step could not start. Please try again.'));
      }
    } finally {
      submitting.current = false;
      setRunning(false);
    }
  };

  return (
    <Dialog open onOpenChange={(o) => !o && !running && onClose()}>
      <DialogContent className="max-h-[90dvh] max-w-lg overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>{description}</DialogDescription>
        </DialogHeader>

        <div aria-live="polite" aria-busy={loading}>
          {loading && (
            <div className="space-y-2">
              <div className="shimmer h-9 rounded-lg" />
              <div className="shimmer h-9 rounded-lg" />
              <div className="shimmer h-14 rounded-lg" />
            </div>
          )}

          {quote && (
            <div className="space-y-3">
              {quote.breakdown.length > 0 && (
                <table className="w-full text-sm">
                  <caption className="sr-only">Cost breakdown</caption>
                  <thead>
                    <tr className="border-b border-border text-xs text-muted-foreground">
                      <th scope="col" className="py-2 text-left font-normal">Item</th>
                      <th scope="col" className="py-2 text-right font-normal">Units</th>
                      <th scope="col" className="py-2 text-right font-normal">Estimate</th>
                    </tr>
                  </thead>
                  <tbody>
                    {quote.breakdown.map((line, i) => (
                      <tr key={`${line.key}-${i}`} className="border-b border-border/60">
                        <td className="py-2 pr-2">
                          <span>{line.label}</span>
                          <span className="block text-[11px] text-muted-foreground">
                            {formatUsd(line.unit_usd)} per {line.unit}
                          </span>
                        </td>
                        <td className="py-2 text-right font-mono text-xs tabular text-muted-foreground">{unitCount(Number(line.units))}</td>
                        <td className="py-2 text-right font-mono text-xs tabular">{formatUsd(line.usd)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}

              <div className="flex items-end justify-between rounded-lg border border-border bg-secondary/40 p-3">
                <div>
                  <p className="text-xs font-medium text-muted-foreground">Estimated cost</p>
                  <p className="font-mono text-2xl font-medium tabular text-foreground">{formatUsd(total)}</p>
                </div>
              </div>

              {(quote.assumptions ?? []).length > 0 && (
                <ul className="space-y-1 text-xs text-muted-foreground">
                  {quote.assumptions.map((n) => (
                    <li key={n}>{n}</li>
                  ))}
                </ul>
              )}

              <p className="text-xs text-muted-foreground">
                Estimated from a built-in price table, not your provider's invoice.
                {localWork && ' Joining the clips runs on this machine.'}
              </p>

              {nothingToDo && <p className="text-sm text-muted-foreground">There is nothing to make right now.</p>}
            </div>
          )}

          {error && (
            <p role="alert" className="mt-3 rounded-lg border border-destructive/30 bg-destructive/10 p-3 text-sm text-destructive">
              {error.message}
              {error.link && (
                <>
                  {' '}
                  <Link to={error.link.to} className="text-foreground underline underline-offset-4">
                    {error.link.label}
                  </Link>
                </>
              )}
            </p>
          )}
        </div>

        <DialogFooter className="gap-2">
          <Button variant="outline" onClick={onClose} disabled={running}>
            Cancel
          </Button>
          <Button onClick={confirm} disabled={!quote || loading || running || nothingToDo}>
            {running && <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />}
            {quote && total > 0 ? `${confirmLabel} (${formatUsd(total)})` : confirmLabel}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
